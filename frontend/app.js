(() => {
  const TOOL_DOT_COLOR = {
    "claude-code": "#f59e0b",
    codex: "#10b981",
    cursor: "#0ea5e9",
    "github-copilot": "#a855f7",
  };

  const EXAMPLES = [
    "Which tool works best with a large monorepo?",
    "I work in Rust — which assistant has the best support?",
    "What are the cheapest options?",
    "How do I migrate from GitHub Copilot to Claude Code?",
  ];

  const ERROR_ANSWER =
    "Couldn't reach Picky. The model may still be warming up — please try again in a few seconds.";

  const chatEl = document.getElementById("chat");
  const formEl = document.getElementById("composer");
  const promptEl = document.getElementById("prompt");
  const sendEl = document.getElementById("send");

  const state = {
    messages: [],
    loading: false,
  };

  function escapeHtml(value) {
    if (value === null || value === undefined) return "";
    return String(value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function escapeAttr(value) {
    return escapeHtml(value);
  }

  function truncate(value, max) {
    const str = String(value || "");
    return str.length > max ? str.slice(0, max - 1) + "…" : str;
  }

  function dotColorFor(toolName) {
    return TOOL_DOT_COLOR[toolName] || "#94a3b8";
  }

  // Inline markdown on an already HTML-escaped string: code spans, links,
  // bold, italic. Code spans are pulled out first so their contents aren't
  // re-interpreted; links are restricted to http(s)/relative URLs.
  function formatSpans(text) {
    return text
      .replace(
        /\[([^\]]+)\]\((https?:\/\/[^\s)]+|\/[^\s)]*)\)/g,
        (_m, label, url) =>
          `<a href="${url}" target="_blank" rel="noopener noreferrer">${label}</a>`,
      )
      .replace(/\*\*([^*]+?)\*\*/g, "<strong>$1</strong>")
      .replace(/__([^_]+?)__/g, "<strong>$1</strong>")
      .replace(/(^|[^*])\*([^*\n]+?)\*(?!\*)/g, "$1<em>$2</em>")
      .replace(/(^|[^_\w])_([^_\n]+?)_(?![_\w])/g, "$1<em>$2</em>");
  }

  function renderInline(text) {
    // Split on `code spans` so their contents aren't treated as markdown,
    // then apply link/bold/italic formatting only to the non-code segments.
    return text
      .split(/(`[^`]+`)/g)
      .map((part) =>
        part.length > 1 && part.startsWith("`") && part.endsWith("`")
          ? `<code>${part.slice(1, -1)}</code>`
          : formatSpans(part),
      )
      .join("");
  }

  // Minimal, dependency-free markdown → HTML for assistant answers.
  // Escapes first (XSS-safe), then handles fenced code, headings, ordered
  // and unordered lists, and paragraphs. Inline styling via renderInline.
  function renderMarkdown(source) {
    const lines = escapeHtml(String(source || "").trim()).split("\n");
    const html = [];
    const para = [];
    let i = 0;

    const flushPara = () => {
      if (para.length) {
        html.push(`<p>${renderInline(para.join(" "))}</p>`);
        para.length = 0;
      }
    };

    while (i < lines.length) {
      const line = lines[i];

      if (/^```/.test(line)) {
        flushPara();
        const code = [];
        i++;
        while (i < lines.length && !/^```\s*$/.test(lines[i])) {
          code.push(lines[i]);
          i++;
        }
        i++; // closing fence
        html.push(`<pre><code>${code.join("\n")}</code></pre>`);
        continue;
      }

      const heading = line.match(/^(#{1,6})\s+(.*)$/);
      if (heading) {
        flushPara();
        html.push(`<h3>${renderInline(heading[2])}</h3>`);
        i++;
        continue;
      }

      if (/^\s*[-*+]\s+/.test(line)) {
        flushPara();
        const items = [];
        while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
          items.push(
            `<li>${renderInline(lines[i].replace(/^\s*[-*+]\s+/, ""))}</li>`,
          );
          i++;
        }
        html.push(`<ul>${items.join("")}</ul>`);
        continue;
      }

      if (/^\s*\d+\.\s+/.test(line)) {
        flushPara();
        const items = [];
        while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
          items.push(
            `<li>${renderInline(lines[i].replace(/^\s*\d+\.\s+/, ""))}</li>`,
          );
          i++;
        }
        html.push(`<ol>${items.join("")}</ol>`);
        continue;
      }

      if (/^\s*$/.test(line)) {
        flushPara();
        i++;
        continue;
      }

      para.push(line.trim());
      i++;
    }

    flushPara();
    return html.join("");
  }

  function renderEmptyState() {
    const cards = EXAMPLES.map(
      (q, i) => `
        <button
          type="button"
          data-example="${escapeAttr(q)}"
          class="example-card group rounded-xl border border-slate-200 bg-white px-4 py-3 text-left text-sm text-slate-700 shadow-sm transition hover:-translate-y-0.5 hover:border-indigo-200 hover:shadow-md focus:outline-none focus:ring-2 focus:ring-indigo-200"
        >
          <span class="block text-[11px] font-medium uppercase tracking-wider text-slate-400">
            Example ${i + 1}
          </span>
          <span class="mt-1 block text-[14px] leading-snug text-slate-800 group-hover:text-indigo-700">
            ${escapeHtml(q)}
          </span>
        </button>
      `,
    ).join("");

    return `
      <div class="fade-in mx-auto max-w-2xl text-center">
        <div class="mb-4 inline-flex h-10 w-10 items-center justify-center rounded-2xl bg-indigo-50 text-indigo-600">
          <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="currentColor" class="h-5 w-5"><path d="M12 2a10 10 0 1 0 10 10A10 10 0 0 0 12 2Zm0 4a6 6 0 1 1-6 6 6 6 0 0 1 6-6Zm0 3a3 3 0 1 0 3 3 3 3 0 0 0-3-3Z"/></svg>
        </div>
        <h2 class="text-lg font-semibold text-slate-900">Ask Picky anything about AI coding tools</h2>
        <p class="mt-1 text-sm text-slate-500">
          Compare features, pricing, IDE support, and migration steps across Claude Code, Codex, Cursor, and GitHub Copilot.
        </p>
        <div class="mt-6 grid grid-cols-1 gap-3 sm:grid-cols-2">
          ${cards}
        </div>
      </div>
    `;
  }

  function renderUserMessage(msg) {
    return `
      <div class="fade-in flex justify-end">
        <div class="max-w-[85%] rounded-2xl bg-indigo-600 px-4 py-2.5 text-white shadow-sm">
          <p class="whitespace-pre-wrap break-words">${escapeHtml(msg.content)}</p>
        </div>
      </div>
    `;
  }

  function renderSourcePills(sources) {
    if (!sources || sources.length === 0) return "";
    const pills = sources
      .map((s) => {
        const color = dotColorFor(s.tool_name || "");
        const title = truncate(s.page_title || s.source_url || "source", 50);
        const url = s.source_url || "#";
        return `
          <a class="source-pill" href="${escapeAttr(url)}" target="_blank" rel="noopener noreferrer">
            <span class="dot" style="background:${color}" aria-hidden="true"></span>
            <span class="label">${escapeHtml(title)}</span>
          </a>
        `;
      })
      .join("");
    const label = sources.length === 1 ? "Source" : "Further reading";
    return `
      <div class="sources">
        <p class="sources-heading">
          <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" fill="currentColor" width="12" height="12" aria-hidden="true"><path d="M4 3.5A1.5 1.5 0 0 1 5.5 2H15a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H5.5A1.5 1.5 0 0 1 4 14.5v-11Zm2 .5v10h8V4H6Z"/><path d="M7.5 6.5h5v1h-5v-1Zm0 2.5h5v1h-5V9Z"/></svg>
          ${label}
        </p>
        <div class="sources-list">${pills}</div>
      </div>
    `;
  }

  function renderAssistantMessage(msg) {
    const isFallback = !!msg.fallback;
    const bubbleClasses = isFallback
      ? "border border-amber-200 bg-amber-50 text-amber-900"
      : "border border-slate-200 bg-white text-slate-900";
    const sources = !isFallback ? renderSourcePills(msg.sources) : "";
    const body = isFallback
      ? `<p class="whitespace-pre-wrap break-words">${escapeHtml(msg.content)}</p>`
      : `<div class="markdown">${renderMarkdown(msg.content)}</div>`;
    return `
      <div class="fade-in flex justify-start">
        <div class="max-w-[85%]">
          <div class="rounded-2xl ${bubbleClasses} px-4 py-2.5 shadow-sm">
            ${body}
            ${sources}
          </div>
        </div>
      </div>
    `;
  }

  function renderMessage(msg) {
    return msg.role === "user"
      ? renderUserMessage(msg)
      : renderAssistantMessage(msg);
  }

  function renderLoading() {
    return `
      <div class="fade-in flex justify-start">
        <div class="max-w-[85%] rounded-2xl border border-slate-200 bg-white px-4 py-3 text-slate-500 shadow-sm">
          <span class="text-[13px]">Picky is thinking</span>
          <span class="dot-pulse ml-1 align-middle"><span></span><span></span><span></span></span>
        </div>
      </div>
    `;
  }

  function renderChat() {
    if (state.messages.length === 0 && !state.loading) {
      chatEl.innerHTML = renderEmptyState();
      wireExampleCards();
      return;
    }
    const items = state.messages.map(renderMessage).join('<div class="h-3"></div>');
    const loading = state.loading
      ? '<div class="h-3"></div>' + renderLoading()
      : "";
    chatEl.innerHTML = items + loading;
    scrollToBottom();
  }

  function wireExampleCards() {
    chatEl.querySelectorAll(".example-card").forEach((btn) => {
      btn.addEventListener("click", () => {
        const q = btn.getAttribute("data-example") || "";
        if (q && !state.loading) sendQuestion(q);
      });
    });
  }

  function scrollToBottom() {
    requestAnimationFrame(() => {
      chatEl.scrollTo({ top: chatEl.scrollHeight, behavior: "smooth" });
    });
  }

  function setLoading(isLoading) {
    state.loading = isLoading;
    promptEl.disabled = isLoading;
    sendEl.disabled = isLoading;
  }

  async function sendQuestion(question) {
    const trimmed = (question || "").trim();
    if (!trimmed || state.loading) return;

    state.messages.push({ role: "user", content: trimmed });
    setLoading(true);
    promptEl.value = "";
    autosize();
    renderChat();

    try {
      const response = await fetch("/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: trimmed }),
      });

      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }

      const data = await response.json();
      state.messages.push({
        role: "assistant",
        content: data.answer || "",
        sources: data.sources || [],
        fallback: !!data.fallback,
      });
    } catch (err) {
      console.error("chat request failed:", err);
      state.messages.push({
        role: "assistant",
        content: ERROR_ANSWER,
        sources: [],
        fallback: true,
      });
    } finally {
      setLoading(false);
      renderChat();
      promptEl.focus();
    }
  }

  function autosize() {
    promptEl.style.height = "auto";
    promptEl.style.height = Math.min(promptEl.scrollHeight, 152) + "px";
  }

  formEl.addEventListener("submit", (e) => {
    e.preventDefault();
    sendQuestion(promptEl.value);
  });

  promptEl.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendQuestion(promptEl.value);
    }
  });

  promptEl.addEventListener("input", autosize);

  renderChat();
  promptEl.focus();
})();
