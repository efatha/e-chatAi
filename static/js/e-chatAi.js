/**
 * Efatha's e-Chat Logic
 * The server runs an independent agent, and an API agent when Gemini or Grok is active.
 */

// DOM elements
const msgInput = document.getElementById("message-input");
const sendMsgBtn = document.querySelector(".send-message");
const eChatBody = document.querySelector(".chat-body");
const eFile = document.querySelector("#e-file");
const fileUploadWrapper = document.querySelector(".file-upload-wrapper");
const memoryLinks = document.querySelector("#memory-links");
const memorySearch = document.querySelector("#memory-search-input");
const memoryCount = document.querySelector("#memory-count");
const newConversationButton = document.querySelector("#new-conversation");
const memoryToggle = document.querySelector("#memory-toggle");
const memorySide = document.querySelector("#memory-side");
const appShell = document.querySelector(".app-shell");
const chatWelcome = document.querySelector("#chat-welcome");
const THREADS_KEY = "eChatConversationThreads";
const OLD_MEMORY_KEY = "eChatConversationMemory";
const ACTIVE_KEY = "eChatActiveConversation";
const SIDE_KEY = "eChatMemorySide";
let activeConversationId = null;
let memoryFilter = "recent";

const userData = {
  message: null,
  file: { data: null, mime_type: null }
};

const readThreads = () => {
  try {
    const stored = JSON.parse(localStorage.getItem(THREADS_KEY) || "[]");
    return Array.isArray(stored) ? stored : [];
  } catch (_error) {
    return [];
  }
};

const saveThreads = (threads) => {
  localStorage.setItem(THREADS_KEY, JSON.stringify(threads.slice(0, 100)));
};

const newConversationId = () => typeof crypto.randomUUID === "function"
  ? crypto.randomUUID()
  : `${Date.now()}-${Math.random().toString(16).slice(2)}`;

const conversationTitle = (message) => {
  const clean = String(message || "").replace(/\s+/g, " ").trim();
  if (!clean) return "New conversation";
  return clean.length > 38 ? `${clean.slice(0, 38).trim()}…` : clean;
};

const currentThread = () => readThreads().find((thread) => thread.id === activeConversationId);

const clearChatPanel = () => {
  eChatBody.querySelectorAll(":scope > .message").forEach((node) => node.remove());
};

const setWelcomeVisible = (visible) => {
  chatWelcome.hidden = !visible;
};

const phoneLayout = () => window.matchMedia("(max-width: 678px)").matches;

const toggleMemory = () => {
  const isOpen = appShell.classList.toggle("memory-open");
  memoryToggle.setAttribute("aria-expanded", String(isOpen));
  memoryToggle.setAttribute("aria-label", isOpen ? "Close memory" : "Open memory");
};

const closeMemoryOnPhone = () => {
  if (!phoneLayout() || !appShell.classList.contains("memory-open")) return;
  appShell.classList.remove("memory-open");
  memoryToggle.setAttribute("aria-expanded", "false");
  memoryToggle.setAttribute("aria-label", "Open memory");
};

const memoryPreview = (thread) => {
  const messages = Array.isArray(thread.messages) ? thread.messages : [];
  const last = [...messages].reverse().find((item) => item && item.content);
  const text = String((last && last.content) || "").replace(/\s+/g, " ").trim();
  if (!text || text === thread.title) return "";
  return text.length > 78 ? `${text.slice(0, 78).trim()}…` : text;
};

const closeMemoryMenus = () => {
  memoryLinks.querySelectorAll(".memory-menu").forEach((menu) => menu.remove());
  memoryLinks.querySelectorAll(".menu-open").forEach((row) => row.classList.remove("menu-open"));
};

const renderMemoryLinks = (filter = "") => {
  const query = filter.trim().toLowerCase();
  const saved = readThreads();
  const threads = saved.filter((thread) => {
    const title = String(thread.title || "").toLowerCase();
    const preview = memoryPreview(thread).toLowerCase();
    const matchesQuery = !query || title.includes(query) || preview.includes(query);
    const matchesPin = memoryFilter !== "pinned" || thread.pinned;
    return matchesQuery && matchesPin;
  });
  if (memoryCount) {
    const count = saved.length;
    memoryCount.textContent = count === 1 ? "1 chat" : `${count} chats`;
  }
  memoryLinks.innerHTML = "";
  if (!threads.length) {
    const empty = document.createElement("p");
    empty.className = "memory-empty";
    empty.textContent = query
      ? "No memory matches that search."
      : memoryFilter === "pinned"
        ? "No pinned chats yet. Open the menu on a chat and choose Pin."
        : "No saved chats yet. Ask something, and it will appear here.";
    memoryLinks.appendChild(empty);
    return;
  }
  threads.forEach((thread) => {
    const row = document.createElement("div");
    row.className = `memory-row${thread.id === activeConversationId ? " active" : ""}`;

    const link = document.createElement("button");
    link.type = "button";
    link.className = "memory-link";
    const mark = document.createElement("span");
    mark.className = "memory-mark";
    mark.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M8 3h8a2 2 0 0 1 2 2v16l-6-3-6 3V5a2 2 0 0 1 2-2z"/></svg>';
    const copy = document.createElement("span");
    copy.className = "memory-copy";
    const title = document.createElement("span");
    title.className = "memory-title";
    title.textContent = thread.title || "Conversation";
    link.appendChild(title);
    const previewText = memoryPreview(thread);
    if (previewText) {
      const preview = document.createElement("span");
      preview.className = "memory-preview";
      preview.textContent = previewText;
      link.appendChild(preview);
    }
    copy.append(title);
    if (previewText) copy.append(link.querySelector(".memory-preview"));
    link.append(mark, copy);
    link.addEventListener("click", () => openConversation(thread.id));

    const more = document.createElement("button");
    more.type = "button";
    more.className = "memory-more";
    more.textContent = "⋯";
    more.setAttribute("aria-label", `Actions for ${thread.title || "conversation"}`);
    more.addEventListener("click", (event) => {
      event.stopPropagation();
      const open = row.classList.contains("menu-open");
      closeMemoryMenus();
      if (open) return;
      row.classList.add("menu-open");
      const menu = document.createElement("div");
      menu.className = "memory-menu";
      const pin = document.createElement("button");
      pin.type = "button";
      pin.textContent = thread.pinned ? "Unpin" : "Pin";
      pin.addEventListener("click", () => togglePin(thread.id));
      const rename = document.createElement("button");
      rename.type = "button";
      rename.textContent = "Edit";
      rename.addEventListener("click", () => {
        closeMemoryMenus();
        beginRename(row, thread.id);
      });
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "memory-delete";
      remove.textContent = "Delete";
      remove.addEventListener("click", () => deleteConversation(thread.id, thread.title));
      menu.append(pin, rename, remove);
      row.appendChild(menu);
    });

    row.append(link, more);
    memoryLinks.appendChild(row);
  });
};

const togglePin = (conversationId) => {
  const threads = readThreads();
  const thread = threads.find((item) => item.id === conversationId);
  if (!thread) return;
  thread.pinned = !thread.pinned;
  saveThreads(threads);
  renderMemoryLinks(memorySearch.value);
};

const updateThreadTitle = (conversationId, title) => {
  const clean = String(title || "").replace(/\s+/g, " ").trim();
  if (!clean) return;
  const threads = readThreads();
  const thread = threads.find((item) => item.id === conversationId);
  if (!thread) return;
  thread.title = clean.length > 80 ? `${clean.slice(0, 80).trim()}…` : clean;
  thread.updatedAt = new Date().toISOString();
  saveThreads(threads);
  renderMemoryLinks(memorySearch.value);
};

const beginRename = (row, conversationId) => {
  const thread = readThreads().find((item) => item.id === conversationId);
  if (!thread) return;
  const link = row.querySelector(".memory-link");
  const input = document.createElement("input");
  input.className = "memory-rename";
  input.type = "text";
  input.value = thread.title || "";
  input.setAttribute("aria-label", "Conversation title");
  input.maxLength = 80;
  let finished = false;
  const finish = (save) => {
    if (finished) return;
    finished = true;
    if (save) updateThreadTitle(conversationId, input.value);
    else renderMemoryLinks(memorySearch.value);
  };
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      finish(true);
    }
    if (event.key === "Escape") finish(false);
  });
  input.addEventListener("blur", () => finish(true));
  link.replaceWith(input);
  input.focus();
  input.select();
};

const deleteConversation = (conversationId, title) => {
  const name = title || "this chat";
  if (!window.confirm(`Remove “${name}” from memory on this device?`)) return;
  const threads = readThreads().filter((thread) => thread.id !== conversationId);
  saveThreads(threads);
  if (activeConversationId === conversationId) {
    activeConversationId = null;
    localStorage.removeItem(ACTIVE_KEY);
    clearChatPanel();
    setWelcomeVisible(true);
  }
  renderMemoryLinks(memorySearch.value);
};

const weatherIcon = (kind) => {
  const icons = {
    sun: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4" fill="#f5c542"/><g stroke="#f5c542" stroke-width="2" stroke-linecap="round"><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M19.1 4.9 17 7M7 17l-2.1 2.1"/></g></svg>',
    moon: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="#8eb6ff" d="M15 3a8 8 0 1 0 6 13 7 7 0 1 1-6-13z"/></svg>',
    cloud: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="#c5ccd4" d="M7 18h10a4 4 0 0 0 .4-8 6 6 0 0 0-11.5-1.5A3.5 3.5 0 0 0 7 18z"/></svg>',
    rain: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="#c5ccd4" d="M7 14h10a4 4 0 0 0 .4-8 6 6 0 0 0-11.5-1.5A3.5 3.5 0 0 0 7 14z"/><path stroke="#6aa7ff" stroke-width="2" stroke-linecap="round" d="M8 17l-1 3M12 17l-1 3M16 17l-1 3"/></svg>',
    snow: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="#e8eef5" d="M12 2l1.2 4.2L17 7l-3.8.8L12 12l-1.2-4.2L7 7l3.8-.8zM6 14l.8 2.2L9 17l-2.2.8L6 20l-.8-2.2L3 17l2.2-.8zM18 14l.8 2.2L21 17l-2.2.8L18 20l-.8-2.2L15 17l2.2-.8z"/></svg>',
    storm: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="#9aa3ad" d="M7 13h10a4 4 0 0 0 .4-8 6 6 0 0 0-11.5-1.5A3.5 3.5 0 0 0 7 13z"/><path fill="#f5c542" d="M13 12l-4 6h3l-1 4 5-7h-3z"/></svg>',
    fog: '<svg viewBox="0 0 24 24" aria-hidden="true"><path stroke="#c5c8ce" stroke-width="2" stroke-linecap="round" d="M4 9h16M3 13h18M5 17h14"/></svg>'
  };
  return icons[kind] || icons.cloud;
};

const renderWeather = (card) => {
  const root = document.createElement("div");
  root.className = "weather-card";
  if (card.query) root.dataset.place = card.query;
  const degree = (value) => (value == null ? "—" : `${value}°C`);
  const hours = (card.hours || []).map((hour) => `
    <div class="weather-hour">
      <span>${escapeHtml(hour.time || "")}</span>
      ${weatherIcon(hour.icon)}
      <strong>${hour.rain == null ? "" : `${hour.rain}%`}</strong>
      <b>${hour.temperature == null ? "" : `${hour.temperature}°`}</b>
    </div>`).join("");
  root.innerHTML = `
    <div class="weather-top">
      <div>
        <p class="weather-temp">${degree(card.temperature)}</p>
        <p class="weather-condition">${escapeHtml(card.condition || "")}</p>
        <p class="weather-where">${escapeHtml(card.place || "")}${card.clock ? ` · ${escapeHtml(card.reading || "Last reading")} ${escapeHtml(card.clock)}` : ""}</p>
      </div>
      <div class="weather-mark">${weatherIcon(card.icon)}</div>
    </div>
    <div class="weather-facts">
      <p><span>Today's high</span><strong>${degree(card.high)}</strong></p>
      <p><span>Tonight's low</span><strong>${degree(card.low)}</strong></p>
      <p><span>Rain chance at this reading</span><strong>${card.rain == null ? "—" : `${card.rain}%`}</strong></p>
      <p><span>Humidity</span><strong>${escapeHtml(card.humidity || "—")}</strong></p>
    </div>
    <div class="weather-hours">${hours}</div>
    <p class="weather-source">e-chat</p>`;
  return root;
};

const renderVideo = (video) => {
  if (!video || !video.id) return null;
  const figure = document.createElement("figure");
  figure.className = "chat-video";
  const poster = document.createElement("button");
  poster.type = "button";
  poster.className = "chat-video-poster";
  const image = document.createElement("img");
  image.src = video.thumbnail
    ? `/chat-image?src=${encodeURIComponent(video.thumbnail)}`
    : "";
  image.alt = video.title || "YouTube video";
  poster.appendChild(image);
  const play = document.createElement("span");
  play.className = "chat-video-play";
  play.setAttribute("aria-hidden", "true");
  play.textContent = "▶";
  poster.appendChild(play);
  poster.addEventListener("click", () => {
    const frame = document.createElement("iframe");
    frame.className = "chat-video-frame";
    frame.src = `https://www.youtube-nocookie.com/embed/${encodeURIComponent(video.id)}?autoplay=1&rel=0&modestbranding=1`;
    frame.title = video.title || "YouTube video";
    frame.allow = "accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture";
    frame.allowFullscreen = true;
    frame.style.height = `${poster.offsetHeight}px`;
    poster.replaceWith(frame);
  });
  figure.appendChild(poster);
  const caption = document.createElement("figcaption");
  caption.appendChild(document.createTextNode(video.title || "YouTube"));
  caption.appendChild(document.createTextNode(" · "));
  const link = document.createElement("a");
  link.href = video.url || `https://www.youtube.com/watch?v=${video.id}`;
  link.target = "_blank";
  link.rel = "noopener";
  link.textContent = "YouTube";
  caption.appendChild(link);
  figure.appendChild(caption);
  return figure;
};

const renderCommons = (photo) => {
  if (photo && photo.kind === "trophy") {
    const figure = document.createElement("figure");
    figure.className = "honour-card " + (photo.tone === "green" ? "honour-green" : "honour-gold");
    const plate = document.createElement("div");
    plate.className = "honour-plate";
    const cup = document.createElement("span");
    cup.className = "honour-cup";
    cup.textContent = "🏆";
    const name = document.createElement("strong");
    name.textContent = photo.title || photo.creator || "";
    const award = document.createElement("em");
    award.textContent = photo.award || "";
    plate.append(cup, name, award);
    figure.appendChild(plate);
    const caption = document.createElement("figcaption");
    caption.textContent = (photo.creator || photo.title || "") + " · e-chat";
    figure.appendChild(caption);
    return figure;
  }
  const figure = document.createElement("figure");
  figure.className = "commons-photo";
  const image = document.createElement("img");
  image.src = photo.thumbnail && photo.thumbnail.startsWith("https://")
    ? `/chat-image?src=${encodeURIComponent(photo.thumbnail)}`
    : (photo.thumbnail || "");
  image.addEventListener("error", () => figure.remove());
  image.alt = photo.title || "Wikimedia Commons image";
  figure.appendChild(image);
  const caption = document.createElement("figcaption");
  const credit = document.createElement("a");
  credit.href = photo.page;
  credit.target = "_blank";
  credit.rel = "noopener";
  credit.textContent = photo.creator || "Wikimedia Commons";
  caption.appendChild(credit);
  caption.appendChild(document.createTextNode(" · " + (photo.license || "Commons")));
  figure.appendChild(caption);
  return figure;
};

const renderBible = (card) => {
  const root = document.createElement("article");
  root.className = "bible-card";
  const name = new URLSearchParams(window.location.search).get("name") || "";
  const label = name ? name.charAt(0).toUpperCase() + name.slice(1) : "e-chat";
  const versions = card.versions || [];
  const menu = versions.map((item) =>
    `<button type="button" class="bible-version${item.label === card.version ? " is-current" : ""}" data-code="${escapeHtml(item.code)}">${escapeHtml(item.label)}</button>`
  ).join("");
  const quote = (card.lines || []).length
    ? (card.lines || []).map((line) => `<span class="bible-hit">${escapeHtml(line)}</span>`).join("")
    : `“${(card.verses || []).map((verse) => escapeHtml(verse.text || "")).join(" ")}”`;
  root.innerHTML = `
    <header class="bible-top">
      <p class="bible-ref"><span class="bible-mark" aria-hidden="true">📖</span> ${escapeHtml(label)} <span>·</span> <strong>${escapeHtml(card.reference || "")}</strong></p>
      <div class="bible-picker">
        <button type="button" class="bible-current" aria-haspopup="listbox">${escapeHtml(card.version || "NKJV")}</button>
        <div class="bible-menu" hidden>${menu}</div>
      </div>
    </header>
    ${(card.choices || []).length ? `<div class="bible-books">${(card.choices || []).map((item, index) => `
      <label class="bible-book${item.ok ? "" : " is-off"}">
        <input type="radio" name="bible-book-${escapeHtml(card.chapter || "")}-${escapeHtml(card.start || "")}" value="${escapeHtml(item.book || "")}" ${item.ok && item.book === card.book ? "checked" : ""} ${item.ok ? "" : "disabled"}>
        <span>${escapeHtml(item.label || "")}</span>
      </label>`).join("")}</div>` : ""}
    <p class="bible-quote">${quote || escapeHtml(card.reference || "")}</p>
    ${card.also ? `<p class="bible-also">${escapeHtml(card.also)}</p>` : ""}
    <a class="bible-link" href="${escapeHtml(card.url || "")}" target="_blank" rel="noopener">${escapeHtml((card.host || "").replace(/^https?:\/\/(www\.)?/, ""))}</a>
    <footer class="bible-foot">
      <p>${escapeHtml(card.version_name || "")} · Blue Letter Bible</p>
      <div class="bible-tools">
        <button type="button" class="bible-more">more</button>
        <button type="button" class="bible-tool" data-act="copy" title="Copy">⧉</button>
        <button type="button" class="bible-tool" data-act="share" title="Share">↗</button>
        <button type="button" class="bible-tool" data-act="pin" title="Save">⌂</button>
      </div>
    </footer>
    <div class="bible-overview" hidden></div>`;
  root.dataset.book = card.book || "";
  root.dataset.chapter = card.chapter || "";
  root.dataset.start = card.start || "";
  root.dataset.end = card.end || "";
  root.dataset.version = (card.version || "nkjv").toLowerCase();
  root.dataset.url = card.url || "";
  const pins = JSON.parse(localStorage.getItem("efa-bible-pins") || "[]");
  if (pins.some((item) => item.url === card.url)) root.querySelector('[data-act="pin"]').classList.add("is-on");
  root.querySelectorAll(".bible-book input").forEach((input) => {
    input.addEventListener("change", async () => {
      if (!input.checked) return;
      root.querySelector(".bible-quote").textContent = "Loading this book…";
      const query = new URLSearchParams({
        book: input.value,
        chapter: root.dataset.chapter,
        start: root.dataset.start,
        end: root.dataset.end,
        version: root.dataset.version,
      });
      const response = await fetch(`/bible?${query}`);
      const data = await response.json();
      if (!response.ok || !data.card) {
        root.querySelector(".bible-quote").textContent = "That book did not open.";
        return;
      }
      data.card.choices = card.choices;
      root.replaceWith(renderBible(data.card));
    });
  });
  const more = root.querySelector(".bible-more");
  const overview = root.querySelector(".bible-overview");
  more.addEventListener("click", async () => {
    if (overview.classList.contains("is-open")) {
      overview.classList.remove("is-open");
      more.textContent = "more";
      return;
    }
    if (!overview.dataset.loaded) {
      more.textContent = "more";
      const query = new URLSearchParams({
        book: root.dataset.book,
        chapter: root.dataset.chapter,
        start: root.dataset.start,
        end: root.dataset.end,
      });
      const response = await fetch(`/bible-more?${query}`);
      const data = await response.json();
      if (!response.ok || !data.verses) {
        overview.textContent = "That overview did not open.";
      } else {
        overview.innerHTML = data.verses.map((line) => `<p>${escapeHtml(line)}</p>`).join("")
          + `<p class="bible-overview-note">Chapter overview · Bible Gateway</p>`;
      }
      overview.dataset.loaded = "1";
    }
    overview.hidden = false;
    requestAnimationFrame(() => overview.classList.add("is-open"));
    more.textContent = "less";
  });
  root.querySelector(".bible-current").addEventListener("click", (event) => {
    event.stopPropagation();
    const list = root.querySelector(".bible-menu");
    list.hidden = !list.hidden;
  });
  root.querySelectorAll(".bible-version").forEach((button) => {
    button.addEventListener("click", async () => {
      root.querySelector(".bible-menu").hidden = true;
      const code = button.dataset.code;
      if (card.search) {
        const next = new URL(root.dataset.url);
        next.searchParams.set("t", code.toUpperCase());
        root.dataset.url = next.toString();
        root.querySelector(".bible-link").href = next.toString();
        root.querySelector(".bible-link").textContent = (next.host + next.pathname).replace(/^www\./, "");
        root.querySelector(".bible-current").textContent = button.textContent;
        const full = root.querySelector(".bible-foot p");
        full.textContent = `${button.textContent} · Blue Letter Bible`;
        return;
      }
      root.querySelector(".bible-quote").textContent = "Loading this version…";
      const query = new URLSearchParams({
        book: root.dataset.book,
        chapter: root.dataset.chapter,
        start: root.dataset.start,
        end: root.dataset.end,
        version: code,
      });
      const response = await fetch(`/bible?${query}`);
      const data = await response.json();
      if (!response.ok || !data.card) {
        root.querySelector(".bible-quote").textContent = "That version did not open.";
        return;
      }
      data.card.choices = card.choices;
      const fresh = renderBible(data.card);
      root.replaceWith(fresh);
    });
  });
  root.querySelector('[data-act="copy"]').addEventListener("click", async () => {
    const line = root.querySelector(".bible-quote").textContent;
    try {
      await navigator.clipboard.writeText(line);
    } catch (error) {
      return;
    }
    let note = root.querySelector(".bible-copied");
    if (!note) {
      note = document.createElement("span");
      note.className = "bible-copied";
      note.textContent = "Copied";
      root.appendChild(note);
    }
    note.classList.remove("is-on");
    void note.offsetWidth;
    note.classList.add("is-on");
    clearTimeout(note._hide);
    note._hide = setTimeout(() => note.classList.remove("is-on"), 1400);
  });
  root.querySelector('[data-act="share"]').addEventListener("click", async () => {
    const payload = { title: root.querySelector(".bible-ref").textContent, url: root.dataset.url };
    if (navigator.share) await navigator.share(payload);
    else await navigator.clipboard.writeText(root.dataset.url);
  });
  root.querySelector('[data-act="pin"]').addEventListener("click", (event) => {
    const button = event.currentTarget;
    const saved = JSON.parse(localStorage.getItem("efa-bible-pins") || "[]");
    const key = root.dataset.url;
    const next = saved.filter((item) => item.url !== key);
    if (!button.classList.contains("is-on")) {
      next.unshift({
        url: key,
        reference: card.reference,
        version: root.querySelector(".bible-current").textContent,
        text: root.querySelector(".bible-quote").textContent,
      });
    }
    localStorage.setItem("efa-bible-pins", JSON.stringify(next.slice(0, 30)));
    button.classList.toggle("is-on");
  });
  document.addEventListener("click", () => {
    const list = root.querySelector(".bible-menu");
    if (list) list.hidden = true;
  });
  return root;
};

const renderTranslation = (card) => {
  const root = document.createElement("div");
  root.className = "translate-card";
  const rows = (card.rows || []).map((row) => `
    <tr>
      <td>${escapeHtml(row.pronoun || "")}</td>
      <td class="tr-form">${escapeHtml(row.form || "")}</td>
      <td>${escapeHtml(row.english || "")}</td>
    </tr>`).join("");
  const examples = (card.examples || []).map((item) =>
    `<li><span class="tr-form">${escapeHtml(item.phrase || "")}</span> – ${escapeHtml(item.meaning || "")}</li>`
  ).join("");
  const table = rows ? `
    <p class="tr-note">Present tense</p>
    <table class="tr-table">
      <thead><tr><th>Pronoun</th><th>Conjugation</th><th>English</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>` : "";
    const list = examples
      ? `<p class="tr-note">${card.kind === "sentence" ? "Breakdown" : "Common examples"}</p><ul class="tr-examples">${examples}</ul>`
      : "";
  const others = (card.others || []).map((item) =>
    `<li><span class="tr-form">${escapeHtml(item.phrase || "")}</span> – ${escapeHtml(item.meaning || "")}</li>`
  ).join("");
  const otherList = others ? `<p class="tr-note">Every language</p><ul class="tr-examples">${others}</ul>` : "";
  root.innerHTML = `
    <p class="tr-word">${escapeHtml(card.word || "")}</p>
    ${table}${list}${otherList}`;
  return root;
};

const formMark = (mark) => {
  const kind = mark === "W" ? "win" : mark === "D" ? "draw" : mark === "L" ? "loss" : "none";
  const glyph = mark === "W" ? "✓" : mark === "D" ? "–" : mark === "L" ? "×" : "";
  return `<span class="form-mark ${kind}" aria-label="${kind}">${glyph}</span>`;
};

const renderStanding = (card) => {
  const root = document.createElement("section");
  root.className = "standings";
  const head = document.createElement("header");
  head.innerHTML = `<p class="standings-title">STANDINGS</p><p class="standings-group">${escapeHtml(card.group || "")}</p>`;
  root.appendChild(head);
  const table = document.createElement("table");
  table.className = "standings-table";
  const showForm = (card.rows || []).some((row) => (row.form || []).length);
  table.innerHTML = `
    <thead>
      <tr>
        <th></th><th>Club</th>
        <th>MP</th><th>W</th><th>D</th><th>L</th><th>GF</th><th>GA</th><th class="gd">GD</th><th>Pts</th>
        ${showForm ? "<th>Form</th>" : ""}
      </tr>
    </thead>`;
  const body = document.createElement("tbody");
  (card.rows || []).forEach((row) => {
    const cells = row.cells || [];
    const form = (row.form || []).slice(-5);
    const formCell = !showForm
      ? ""
      : form.length
        ? `<td class="form">${form.map(formMark).join("")}</td>`
        : `<td class="form"></td>`;
    const line = document.createElement("tr");
    if (row.asked) line.className = "asked";
    line.innerHTML = `
      <td class="rank">${escapeHtml(row.rank || "")}</td>
      <td class="club"><span class="club-line"><img src="${escapeHtml(row.logo || "")}" alt="" onerror="this.remove()"><span>${escapeHtml(row.team || "")}</span></span></td>
      ${cells.map((value, index) => `<td class="${index === 6 ? "gd" : ""}${index === 7 ? "pts" : ""}">${escapeHtml(value || "")}</td>`).join("")}
      ${formCell}</tr>`;
    body.appendChild(line);
  });
  table.appendChild(body);
  root.appendChild(table);
  if (showForm) {
    const legend = document.createElement("div");
    legend.className = "form-legend";
    legend.innerHTML = `
      <p>Last matches</p>
      <p>${formMark("W")} Win</p>
      <p>${formMark("D")} Draw</p>
      <p>${formMark("L")} Loss</p>`;
    root.appendChild(legend);
  }
  return root;
};

const renderSquad = (card) => {
  const root = document.createElement("div");
  root.className = "xi-set";
  const head = document.createElement("div");
  head.className = "xi-head";
  if (card.logo) {
    const logo = document.createElement("img");
    logo.className = "xi-logo";
    logo.alt = "";
    logo.src = `/chat-image?src=${encodeURIComponent(card.logo)}`;
    logo.addEventListener("error", () => logo.remove());
    head.appendChild(logo);
  }
  if (card.title) {
    const title = document.createElement("p");
    title.className = "xi-title";
    title.textContent = card.formation ? `${card.title}, ${card.formation}` : card.title;
    head.appendChild(title);
  }
  if (head.childNodes.length) root.appendChild(head);
  const pitch = document.createElement("div");
  pitch.className = "xi-board";
  (card.players || []).forEach((player) => {
    const spot = document.createElement("div");
    spot.className = "xi-player";
    const x = Math.min(0.86, Math.max(0.14, Number(player.x) || 0.5));
    const y = Math.min(0.92, Math.max(0.07, Number(player.y) || 0.5));
    spot.style.left = `${x * 100}%`;
    spot.style.top = `${y * 100}%`;
    spot.style.zIndex = String(30 - Math.round(y * 20));
    const face = document.createElement("div");
    face.className = "xi-face";
    const missing = document.createElement("span");
    missing.className = "xi-missing";
    missing.innerHTML = `<svg viewBox="0 0 40 40" aria-hidden="true"><circle cx="20" cy="20" r="20" fill="#3a3a3a"/><circle cx="20" cy="15" r="6" fill="#bdbdbd"/><path d="M7 36c2.2-8 6.8-11 13-11s10.8 3 13 11" fill="#bdbdbd"/></svg>`;
    face.appendChild(missing);
    if (player.image) {
      const image = document.createElement("img");
      image.alt = "";
      const dropPhoto = () => image.remove();
      image.addEventListener("error", dropPhoto);
      image.addEventListener("load", () => {
        if (!image.naturalWidth) {
          dropPhoto();
          return;
        }
        try {
          const sample = document.createElement("canvas");
          sample.width = 8;
          sample.height = 8;
          const ctx = sample.getContext("2d");
          ctx.drawImage(image, 0, 0, 8, 8);
          const pixels = ctx.getImageData(0, 0, 8, 8).data;
          let visible = 0;
          for (let i = 3; i < pixels.length; i += 4) {
            if (pixels[i] > 24) visible += 1;
          }
          if (visible < 8) dropPhoto();
        } catch (err) {
          /* a readable photo stays on top of the icon */
        }
      });
      image.src = `/chat-image?src=${encodeURIComponent(player.image)}`;
      face.appendChild(image);
    }
    if (player.keeper) {
      const glove = document.createElement("span");
      glove.className = "xi-gk";
      glove.textContent = "GK";
      face.appendChild(glove);
    }
    if (player.captain) {
      const armband = document.createElement("span");
      armband.className = "xi-captain";
      armband.textContent = "C";
      face.appendChild(armband);
    }
    const plate = document.createElement("span");
    plate.className = "xi-plate";
    const label = document.createElement("strong");
    const shirt = player.shirt ? `${player.shirt}. ` : "";
    label.textContent = `${shirt}${player.name || ""}`.trim();
    plate.appendChild(label);
    if (player.country) {
      const country = document.createElement("em");
      if (player.flag) {
        const flag = document.createElement("img");
        flag.alt = "";
        flag.src = `/chat-image?src=${encodeURIComponent(player.flag)}`;
        flag.addEventListener("error", () => flag.remove());
        country.appendChild(flag);
      }
      country.appendChild(document.createTextNode(player.country));
      plate.appendChild(country);
    }
    spot.append(face, plate);
    pitch.appendChild(spot);
  });
  root.appendChild(pitch);
  return root;
};

const renderSports = (card) => {
  if (card && card.kind === "xi") {
    const boards = card.boards || [card];
    if (boards.length === 1) return renderSquad(boards[0]);
    const wrap = document.createElement("div");
    boards.forEach((board) => wrap.appendChild(renderSquad(board)));
    return wrap;
  }
  if (card && card.kind === "standing") return renderStanding(card);
  const root = document.createElement("div");
  root.className = "match-board";
  const title = document.createElement("p");
  title.className = "match-board-title";
  title.textContent = card.title || "Matches";
  root.appendChild(title);
  (card.matches || []).forEach((match) => {
    const row = document.createElement("article");
    row.className = "match-row";
    const logo = (src, alt) => src
      ? `<img class="match-logo" src="${escapeHtml(src)}" alt="">`
      : "";
    row.innerHTML = `
      <div class="match-line">
        ${logo(match.homeLogo, match.home)}
        <span class="team-chip">${escapeHtml(match.home || "")}</span>
      </div>
      <span class="score-chip">${escapeHtml(match.score || "vs")}</span>
      <div class="match-line">
        ${logo(match.awayLogo, match.away)}
        <span class="team-chip">${escapeHtml(match.away || "")}</span>
      </div>
      <p class="match-detail">${escapeHtml(match.detail || "")}</p>`;
    root.appendChild(row);
  });
  return root;
};

const renderPortrait = (photo) => {
  const src = photo && typeof photo === "object" ? photo.src : "";
  if (!src) return null;
  const figure = document.createElement("figure");
  figure.className = "sports-portrait";
  const image = document.createElement("img");
  image.src = src;
  image.alt = photo.alt || "";
  image.addEventListener("error", () => figure.remove());
  figure.appendChild(image);
  if (photo.caption) {
    const caption = document.createElement("figcaption");
    caption.textContent = photo.caption;
    figure.appendChild(caption);
  }
  return figure;
};

const highlightMarks = (html) => String(html || "").replace(
  /⟦([^⟧]+)⟧/g,
  '<span class="grad-text">$1</span>'
);

const paintDefinition = (text) => {
  const escaped = escapeHtml(String(text || "")).replace(/\n/g, "<br>");
  const marks = escaped.match(/(^|<br>)- /g) || [];
  if (marks.length >= 2) {
    return escaped.replace(/((?:(?:^|<br>)- [^<]+)+)/g, (block) => {
      const lines = block.split(/<br>/).filter((line) => line.trim()).map((line) => {
        const body = line.replace(/^- /, "");
        const split = body.match(/^([^:]+):\s*(.*)$/);
        const words = split
          ? `<strong>${split[1]}:</strong> ${split[2]}`
          : body;
        return `<span class="advice-line">- ${words}</span>`;
      });
      return `<span class="advice-list">${lines.join("")}</span>`;
    });
  }
  return escaped.replace(/(^|<br>|[.!?]\s*)- ([^<]+)/, (all, lead, body) =>
    `${lead}<span class="def-lead">- ${body}</span>`);
};

const SEARCH_NOTE = "e-chat search";

const peelSearchNote = (text) => {
  const raw = String(text || "").replace(/`e-chat search`/g, SEARCH_NOTE);
  const at = raw.lastIndexOf(SEARCH_NOTE);
  if (at < 0) return { body: raw, note: "" };
  return { body: raw.slice(0, at).replace(/\s+$/, ""), note: SEARCH_NOTE };
};

const appendSearchNote = (host, note) => {
  if (!note || !host) return;
  const line = document.createElement("p");
  line.className = "search-note";
  line.textContent = note;
  host.appendChild(line);
};

const renderPlaceMap = (map) => {
  const board = document.createElement("div");
  board.className = "place-map";
  const frame = document.createElement("iframe");
  const query = encodeURIComponent(map.query || map.label || "");
  frame.src = `https://maps.google.com/maps?q=${query}&z=6&output=embed`;
  frame.title = map.label ? `Map of ${map.label}` : "Map";
  frame.loading = "lazy";
  frame.referrerPolicy = "no-referrer-when-downgrade";
  board.appendChild(frame);
  return board;
};

const countryFlag = (code) => {
  const letters = String(code || "").toLowerCase();
  if (!/^[a-z]{2}$/.test(letters)) return "";
  return `<img class="cmp-flag" src="https://flagcdn.com/w40/${letters}.png" alt="" width="22" height="16">`;
};

const compareCell = (text, mark, value, other) => {
  const pill = `<span class="cmp-pill ${mark}">${escapeHtml(text || "No figure")}</span>`;
  const amount = (item) => (item === null || item === undefined || item === "" ? NaN : Number(item));
  const numbers = [amount(value), amount(other)].filter((item) => Number.isFinite(item));
  const peak = Math.max(...numbers.map((item) => Math.abs(item)), 0);
  if (!Number.isFinite(amount(value)) || peak <= 0) return pill;
  const width = Math.max(8, Math.round((Math.abs(Number(value)) / peak) * 100));
  return `${pill}<span class="cmp-track"><span class="cmp-bar ${mark}" style="width:${width}%"></span></span>`;
};

const COMPARE_ICONS = {
  "GDP": ["M4 19V5M4 19h16M8 16v-5M12 16V8M16 16v-3", "Total economic output"],
  "GDP per person": ["M12 12a3 3 0 1 0 0-6 3 3 0 0 0 0 6zm-7 7a7 7 0 0 1 14 0", "Average output per person"],
  "Real GDP growth": ["M4 16l5-5 3 3 8-8M14 6h6v6", "Economic growth rate"],
  "Inflation": ["M12 3v18M8 7h6a3 3 0 0 1 0 6H9a3 3 0 0 0 0 6h7", "Price increase rate"],
  "Services share of GDP": ["M12 3l2 4 4 .5-3 3 .8 4.5L12 13l-3.8 2 0.8-4.5-3-3L10 7z", "Share of services in the economy"],
  "Agriculture share of GDP": ["M12 21V10M12 10C9 10 6 8 5 4c4 0 7 2 7 6zm0 0c3 0 6-2 7-6-4 0-7 2-7 6z", "Share of agriculture"],
  "Foreign investment": ["M4 20V10M10 20V4M16 20v-8M22 20H2", "Investment from abroad"],
  "Government debt": ["M6 3h9l3 3v15H6zM15 3v3h3M8 12h8M8 16h5", "Debt relative to GDP"],
  "Life expectancy": ["M12 20s-7-4.4-7-9a4 4 0 0 1 7-2 4 4 0 0 1 7 2c0 4.6-7 9-7 9z", "Years at birth"],
  "Electricity access": ["M13 2L4 14h7l-1 8 9-12h-7z", "People with electricity"],
  "Internet users": ["M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM3 12h18M12 3c2.5 2.6 3.8 5.7 3.8 9s-1.3 6.4-3.8 9c-2.5-2.6-3.8-5.7-3.8-9s1.3-6.4 3.8-9z", "People online"],
  "Poverty at $2.15 a day": ["M4 10l8-6 8 6v9H4zM10 19v-5h4v5", "People below the poverty line"],
  "Unemployment": ["M8 7V6a4 4 0 0 1 8 0v1M4 9h16v10H4z", "People without work"],
  "Homicides per 100,000": ["M12 3l7 3v6c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6z", "Homicides per 100,000 people"]
};

const compareIcon = (label) => {
  const [path, hint] = COMPARE_ICONS[label] || ["M4 19V5M4 19h16M8 16v-5M12 16V8M16 16v-3", ""];
  return `<span class="cmp-ico" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="${path}"/></svg></span><span class="cmp-name"><strong>${escapeHtml(label)}</strong>${hint ? `<small>${escapeHtml(hint)}</small>` : ""}</span>`;
};

const renderCompare = (card) => {
  const board = document.createElement("div");
  board.className = "compare-board";
  const leftMark = (ahead) => ahead === "left" ? "is-ahead" : ahead === "right" ? "is-behind" : "is-empty";
  const rightMark = (ahead) => ahead === "right" ? "is-ahead" : ahead === "left" ? "is-behind" : "is-empty";
  const leftFlag = countryFlag(card.leftCode);
  const rightFlag = countryFlag(card.rightCode);
  const years = [...new Set((card.rows || []).map((row) => {
    const match = String(row.left || row.right || "").match(/\((20\d{2})\)/);
    return match ? match[1] : "";
  }).filter(Boolean))];
  const yearNote = years.length === 1 ? years[0] : "latest published year";
  const body = (card.rows || []).map((row) => `
    <tr>
      <th scope="row">${compareIcon(row.label || "")}</th>
      <td>${compareCell(row.left, leftMark(row.ahead), row.leftValue, row.rightValue)}</td>
      <td>${compareCell(row.right, rightMark(row.ahead), row.rightValue, row.leftValue)}</td>
    </tr>`).join("");
  board.innerHTML = `
    <div class="cmp-head">
      <span class="cmp-country">${leftFlag}${escapeHtml(card.left || "")}</span>
      <div class="cmp-title">
        <span><strong>Economic key indicators</strong><small>${escapeHtml(yearNote)}</small></span>
      </div>
      <span class="cmp-country">${rightFlag}${escapeHtml(card.right || "")}</span>
    </div>
    <table>
      <thead>
        <tr>
          <th scope="col">Measure</th>
          <th scope="col">${escapeHtml(card.left || "")}</th>
          <th scope="col">${escapeHtml(card.right || "")}</th>
        </tr>
      </thead>
      <tbody>${body}</tbody>
    </table>
    ${card.insight ? `<p class="cmp-insight"><strong>Key point.</strong> ${escapeHtml(card.insight)}</p>` : ""}
  `;
  return board;
};

const renderStoredMessage = (item) => {
  if (!item || !["user", "assistant"].includes(item.role)) return;
  const classes = item.role === "user" ? "user-message" : "bot-message";
  const avatar = item.role === "assistant"
    ? '<img class="bot-avatar" src="/static/images/artificial-intelligence.gif" alt="">'
    : "";
  const peeled = peelSearchNote(item.content || "");
  const hasFence = /```[a-zA-Z0-9+#]*\n[\s\S]*?```/.test(peeled.body);
  const body = hasFence
    ? highlightMarks(renderReply(peeled.body, []))
    : (/\[[^\]]+\]\(https?:\/\//.test(peeled.body)
      ? highlightMarks(formatMarked(peeled.body))
      : highlightMarks(paintDefinition(peeled.body)));
  const element = createMsgElement(
    `${avatar}<div class="message-text">${body}</div>`,
    classes
  );
  if (item.weather) {
    element.querySelector(".message-text").classList.add("weather-bubble");
    element.querySelector(".message-text").appendChild(renderWeather(item.weather));
  }
  const storedPhotos = Array.isArray(item.commons)
    ? item.commons
    : (item.commons ? [item.commons] : []);
  (item.videos || []).forEach((video) => {
    const figure = renderVideo(video);
    if (figure) element.querySelector(".message-text").appendChild(figure);
  });
  storedPhotos.forEach((photo) => {
    const figure = renderCommons(photo);
    const host = element.querySelector(".message-text");
    if (photo.place === "top") host.prepend(figure);
    else host.appendChild(figure);
  });
  appendSearchNote(element.querySelector(".message-text"), peeled.note);
  if (item.compare) {
    const host = element.querySelector(".message-text");
    host.classList.add("compare-bubble");
    host.appendChild(renderCompare(item.compare));
  }
  if (item.map) {
    const host = element.querySelector(".message-text");
    host.classList.add("map-bubble");
    host.appendChild(renderPlaceMap(item.map));
  }
  if (item.bible) {
    const host = element.querySelector(".message-text");
    host.classList.add("bible-bubble");
    host.textContent = "";
    host.appendChild(renderBible(item.bible));
  }
  if (item.translation) element.querySelector(".message-text").appendChild(renderTranslation(item.translation));
  if (item.sports && item.sports.kind === "standing") {
    element.classList.add("has-standings");
    element.appendChild(renderSports(item.sports));
  } else if (item.sports) element.querySelector(".message-text").appendChild(renderSports(item.sports));
  const storedPhoto = renderPortrait(item.portrait);
  if (storedPhoto) element.querySelector(".message-text").appendChild(storedPhoto);
  eChatBody.insertBefore(element, eChatBody.querySelector(".echat-footer"));
};

const openConversation = (conversationId) => {
  const thread = readThreads().find((item) => item.id === conversationId);
  if (!thread) return;
  activeConversationId = thread.id;
  localStorage.setItem(ACTIVE_KEY, thread.id);
  clearChatPanel();
  setWelcomeVisible(false);
  (thread.messages || []).forEach(renderStoredMessage);
  renderMemoryLinks(memorySearch.value);
  eChatBody.scrollTo({ top: eChatBody.scrollHeight });
  closeMemoryOnPhone();
};

const startNewConversation = () => {
  activeConversationId = null;
  localStorage.removeItem(ACTIVE_KEY);
  clearChatPanel();
  setWelcomeVisible(true);
  renderMemoryLinks(memorySearch.value);
  closeMemoryOnPhone();
  msgInput.focus();
};

const ensureConversation = (firstMessage) => {
  if (activeConversationId && currentThread()) return currentThread();
  const id = newConversationId();
  const thread = {
    id,
    title: conversationTitle(firstMessage),
    messages: [],
    updatedAt: new Date().toISOString()
  };
  const threads = readThreads();
  threads.unshift(thread);
  saveThreads(threads);
  activeConversationId = id;
  localStorage.setItem(ACTIVE_KEY, id);
  setWelcomeVisible(false);
  renderMemoryLinks(memorySearch.value);
  return thread;
};

const addThreadMessage = (conversationId, role, content, dictionary, weather, commons, translation, sports, portrait, videos, bible, map, compare) => {
  const threads = readThreads();
  const index = threads.findIndex((thread) => thread.id === conversationId);
  if (index < 0) return;
  threads[index].messages = Array.isArray(threads[index].messages) ? threads[index].messages : [];
  const message = { role, content, created_at: new Date().toISOString() };
  if (dictionary) message.dictionary = dictionary;
  if (weather) message.weather = weather;
  if (commons) message.commons = commons;
  if (translation) message.translation = translation;
  if (sports) message.sports = sports;
  if (portrait) message.portrait = portrait;
  if (videos) message.videos = videos;
  if (bible) message.bible = bible;
  if (map) message.map = map;
  if (compare) message.compare = compare;
  threads[index].messages.push(message);
  threads[index].updatedAt = new Date().toISOString();
  const [updated] = threads.splice(index, 1);
  threads.unshift(updated);
  saveThreads(threads);
  renderMemoryLinks(memorySearch.value);
};

const migrateOldMemory = () => {
  try {
    if (readThreads().length) return;
    const oldMessages = JSON.parse(localStorage.getItem(OLD_MEMORY_KEY) || "[]");
    if (!Array.isArray(oldMessages) || !oldMessages.length) return;
    const firstUser = oldMessages.find((item) => item.role === "user");
    saveThreads([{
      id: newConversationId(),
      title: conversationTitle(firstUser && firstUser.content),
      messages: oldMessages,
      updatedAt: new Date().toISOString()
    }]);
    localStorage.removeItem(OLD_MEMORY_KEY);
  } catch (_error) {
    localStorage.removeItem(OLD_MEMORY_KEY);
  }
};

// Helper to create message elements
const createMsgElement = (content, classes) => {
  const div = document.createElement("div");
  div.classList.add("message", classes);
  div.innerHTML = content;
  return div;
};

const finishMessage = (incomingMsgDiv) => {
  incomingMsgDiv.classList.remove("thinking");
  eChatBody.scrollTo({ top: eChatBody.scrollHeight, behavior: "smooth" });
};

const escapeHtml = (value) => String(value ?? "")
  .replace(/&/g, "&amp;")
  .replace(/</g, "&lt;")
  .replace(/>/g, "&gt;");

const colorWords = (escaped) => escaped.replace(
  /\b(python|java|javascript|html|css|code)\b/gi,
  (word) => {
    const key = word.toLowerCase() === "javascript" ? "js" : word.toLowerCase();
    return `<span class="tok-word tok-${key}">${word}</span>`;
  }
);

const indentGuides = (line) => {
  const spaces = (line.match(/^( *)/) || [""])[0];
  const steps = Math.floor(spaces.length / 2);
  const leftover = spaces.length % 2;
  let guides = "";
  for (let i = 0; i < steps; i += 1) guides += '<span class="indent-guide">  </span>';
  if (leftover) guides += " ";
  return { guides, body: line.slice(spaces.length) };
};

const paintHtml = (body) => {
  let src = escapeHtml(body);
  src = src.replace(/(&lt;!--[\s\S]*?--&gt;)/g, '<span class="tok-c">$1</span>');
  src = src.replace(/(&lt;!DOCTYPE)(\s+)([a-zA-Z]+)/gi, '<span class="tok-punct">$1</span>$2<span class="tok-name">$3</span>');
  src = src.replace(/(&lt;\/?)([a-zA-Z][\w-]*)([^&]*?)(\/?&gt;)/g, (_full, open, tag, rest, close) => {
    const attrs = rest.replace(
      /([a-zA-Z_:][\w:.-]*)(=)("[^"]*")/g,
      '<span class="tok-attr">$1</span><span class="tok-punct">$2</span><span class="tok-str">$3</span>'
    );
    return `<span class="tok-punct">${open}</span><span class="tok-tag">${tag}</span>${attrs}<span class="tok-punct">${close}</span>`;
  });
  src = src.replace(/(^|[{;])\s*([a-zA-Z-]+)(\s*:)/g, '$1 <span class="tok-attr">$2</span><span class="tok-punct">$3</span>');
  return src;
};

const paintCode = (body, language) => {
  let src = escapeHtml(body);
  const held = [];
  const hold = (match) => {
    held.push(match);
    return `\u0000${held.length - 1}\u0000`;
  };
  if (language === "css") {
    src = src.replace(/\/\*[\s\S]*?\*\//g, hold);
    src = src.replace(/#[0-9a-fA-F]{3,8}\b/g, hold);
  } else {
    src = src.replace(/(&quot;[^&]*&quot;|"[^"\n]*"|'[^'\n]*')/g, hold);
    src = src.replace(/\/\/[^\n]*/g, hold);
  }
  src = src.replace(/\b(\d+(?:\.\d+)?)\b/g, '<span class="tok-num">$1</span>');
  if (language === "css") {
    src = src.replace(/(^|[{;])\s*([a-zA-Z-]+)(\s*:)/g, '$1<span class="tok-attr">$2</span><span class="tok-punct">$3</span>');
  } else {
    src = src.replace(/\b(def|class|return|if|else|for|while|import|from|public|static|void|new|function|const|let|var|print)\b/g, '<span class="tok-key">$1</span>');
    src = src.replace(/\b([A-Za-z_][\w]*)(?=\s*\()/g, '<span class="tok-fn">$1</span>');
  }
  return src.replace(/\u0000(\d+)\u0000/g, (_full, index) => {
    const text = held[Number(index)];
    const kind = language === "css" && text.startsWith("#") ? "tok-num" : (text.startsWith("/") ? "tok-c" : "tok-str");
    return `<span class="${kind}">${text}</span>`;
  });
};

const highlightCode = (code, language) => {
  const lang = (language || "").toLowerCase();
  const htmlLike = lang === "html" || (lang !== "css" && lang !== "javascript" && /<\s*\/?[a-z!]/i.test(code));
  const lines = String(code).replace(/\n$/, "").split("\n");
  return lines.map((line, index) => {
    const { guides, body } = indentGuides(line);
    const painted = htmlLike ? paintHtml(body) : paintCode(body, lang);
    const number = String(index + 1);
    return `<div class="code-line"><span class="ln">${number}</span><span class="code-text">${guides}${painted}</span></div>`;
  }).join("");
};

const COPY_ICON = '<svg width="14" height="14" viewBox="0 0 24 24" aria-hidden="true"><rect x="8" y="8" width="12" height="12" rx="2" fill="none" stroke="currentColor" stroke-width="2"/><path d="M4 16V6a2 2 0 0 1 2-2h10" fill="none" stroke="currentColor" stroke-width="2"/></svg>';

const renderReply = (text, blocks) => {
  const sourceText = String(text || "");
  const re = /```([a-zA-Z0-9+#]*)\n([\s\S]*?)```/g;
  let html = "";
  let cursor = 0;
  let match;
  while ((match = re.exec(sourceText)) !== null) {
    const prose = sourceText.slice(cursor, match.index).trim();
    if (prose) html += `<div class="reply-prose">${colorWords(escapeHtml(prose)).replace(/\n/g, "<br>")}</div>`;
    const language = (match[1] || "code").toLowerCase();
    const source = match[2].replace(/\n$/, "");
    if (language === "steps") {
      const lines = source.split("\n").map((line) => line.trim()).filter(Boolean);
      html += `<div class="math-card">${lines.map((line) => {
        const answer = line.startsWith("Answer:");
        const text = answer ? line.slice(7).trim() : line;
        return `<p class="${answer ? "math-answer" : "math-line"}">${escapeHtml(text)}</p>`;
      }).join("")}</div>`;
      cursor = match.index + match[0].length;
      continue;
    }
    blocks.push(source);
    const labels = { html: "HTML", python: "Python", java: "Java", css: "CSS", javascript: "JavaScript" };
    const label = labels[language] || language.toUpperCase();
    html += `<div class="code-card"><div class="code-bar"><span>${label}</span><button type="button" class="code-copy" aria-label="Copy code">${COPY_ICON}<span>Copy</span></button></div><div class="code-lines">${highlightCode(source, language)}</div></div>`;
    cursor = match.index + match[0].length;
  }
  const tail = sourceText.slice(cursor).trim();
  if (tail) html += `<div class="reply-prose">${colorWords(escapeHtml(tail)).replace(/\n/g, "<br>")}</div>`;
  if (!html) html = `<div class="reply-prose">${colorWords(escapeHtml(sourceText))}</div>`;
  return html;
};

const formatMarked = (text) => escapeHtml(text)
  .replace(
    /!\[([^\]\n]*)\]\((https:\/\/[^\s)"']+)\)/g,
    (_all, _alt, url) => `<img class="team-flag" alt="" src="/chat-image?src=${encodeURIComponent(url)}">`
  )
  .replace(
    /\[([^\]\n]+)\]\((https:\/\/[^\s)"']+)\)/g,
    '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>'
  )
  .replace(/\*([^*\n]+)\*/g, "<strong>$1</strong>")
  .replace(/_([^_\n]+)_/g, "<em>$1</em>")
  .replace(/`([^`\n]+)`/g, "<code>$1</code>")
  .replace(/\bp\. \d+/g, "<em>$&</em>")
  .replace(/\*/g, "")
  .replace(/\n/g, "<br>");

const wireCopyButtons = (root, blocks) => {
  root.querySelectorAll(".code-copy").forEach((button, index) => {
    button.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(blocks[index] || "");
        const label = button.querySelector("span");
        label.textContent = "Copied";
        button.classList.add("copied");
        setTimeout(() => {
          label.textContent = "Copy";
          button.classList.remove("copied");
        }, 1400);
      } catch (error) {
        console.error("Copy failed:", error);
      }
    });
  });
};

// Ask the server. It uses the independent agent, or the API when that API is active.
const generateEchatResponse = async (incomingMsgDiv, conversationId, sentMessage) => {
  const msgElement = incomingMsgDiv.querySelector(".message-text");
  const thread = readThreads().find((item) => item.id === conversationId);
  const pageName = new URLSearchParams(window.location.search).get("name");
  const payload = {
    message: sentMessage || "",
    conversation_id: conversationId,
    memory: ((thread && thread.messages) || []).slice(-40)
  };
  if (pageName) payload.username = pageName;
  if (thread && thread.focus) payload.focus = thread.focus;
  if (userData.file.data) payload.file = userData.file;
  userData.file = { data: null, mime_type: null };

  try {
    const response = await fetch("/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    let data;
    try {
      data = await response.json();
    } catch (_error) {
      throw new Error(`Backend returned an unreadable response (HTTP ${response.status}).`);
    }

    if (!response.ok) {
      throw new Error(data.error || `Backend request failed (HTTP ${response.status}).`);
    }

    if (data.response) {
      msgElement.classList.remove("backend-error");
      const peeled = peelSearchNote(data.response);
      const replyText = peeled.body;
      const hasCode = /```[a-zA-Z0-9+#]*\n[\s\S]*?```/.test(replyText);
      const hasMarks = /\*[^*\n]+\*/.test(replyText) || /_[^_\n]+_/.test(replyText) || /\bp\. \d+/.test(replyText) || /\[[^\]]+\]\(https?:\/\//.test(replyText);
      if (hasCode) {
        const blocks = [];
        msgElement.innerHTML = highlightMarks(renderReply(replyText, blocks));
        msgElement.style.backgroundColor = "";
        msgElement.style.color = "";
        msgElement.style.padding = "";
        wireCopyButtons(msgElement, blocks);
      } else if (hasMarks) {
        msgElement.innerHTML = highlightMarks(formatMarked(replyText));
        if (data.source === "independent") {
          msgElement.style.backgroundColor = "#397d92";
          msgElement.style.color = "#fff8f2";
        }
      } else {
        msgElement.innerHTML = highlightMarks(paintDefinition(replyText));
        if (data.source === "independent") {
          msgElement.style.backgroundColor = "#397d92";
          msgElement.style.color = "#fff8f2";
        }
      }
      if (data.bible) {
        msgElement.classList.add("bible-bubble");
        msgElement.textContent = "";
        msgElement.appendChild(renderBible(data.bible));
      }
      if (data.weather) {
        msgElement.classList.add("weather-bubble");
        msgElement.appendChild(renderWeather(data.weather));
      }
      if (data.sports && data.sports.kind === "standing") {
        incomingMsgDiv.classList.add("has-standings");
        incomingMsgDiv.appendChild(renderSports(data.sports));
      } else if (data.sports && data.sports.kind === "xi") {
        msgElement.appendChild(renderSports(data.sports));
      }
      const sportsPhoto = renderPortrait(data.portrait);
      if (sportsPhoto) msgElement.appendChild(sportsPhoto);
      if (data.translation) msgElement.appendChild(renderTranslation(data.translation));
      const photos = Array.isArray(data.commons)
        ? data.commons
        : (data.commons && data.commons.thumbnail ? [data.commons] : []);
      (data.videos || []).forEach((video) => {
        const figure = renderVideo(video);
        if (figure) msgElement.appendChild(figure);
      });
      photos.forEach((photo) => {
        const figure = renderCommons(photo);
        if (photo.place === "top") msgElement.prepend(figure);
        else msgElement.appendChild(figure);
      });
      appendSearchNote(msgElement, peeled.note);
      if (typeof data.portrait === "string" && data.portrait) {
        const photo = document.createElement("img");
        photo.className = "creator-photo";
        photo.src = data.portrait;
        photo.alt = "";
        photo.addEventListener("error", () => photo.remove());
        msgElement.prepend(photo);
        const projects = document.createElement("div");
        projects.className = "creator-projects";
        (data.projects || []).forEach((project) => {
          const link = document.createElement("a");
          link.className = "creator-project";
          link.href = project.url;
          link.target = "_blank";
          link.rel = "noopener";
          link.innerHTML = `<img src="${project.icon}" alt=""> <span><strong>${escapeHtml(project.name || "")}</strong> ${escapeHtml(project.note || "")}</span>`;
          projects.appendChild(link);
        });
        if (projects.childElementCount) msgElement.appendChild(projects);
        const asks = document.createElement("div");
        asks.className = "creator-asks";
        (data.followups || []).forEach((question) => {
          const button = document.createElement("button");
          button.type = "button";
          button.className = "creator-ask";
          button.textContent = question;
          button.addEventListener("click", () => {
            msgInput.value = question;
            handleOutgoingMsg();
          });
          asks.appendChild(button);
        });
        if (asks.childElementCount) msgElement.appendChild(asks);
      }
      if (data.focus) {
        const saved = readThreads();
        const savedIndex = saved.findIndex((item) => item.id === conversationId);
        if (savedIndex >= 0) {
          saved[savedIndex].focus = data.focus;
          saveThreads(saved);
        }
      }
      if (data.compare) {
        msgElement.classList.add("compare-bubble");
        msgElement.appendChild(renderCompare(data.compare));
      }
      finishMessage(incomingMsgDiv);
      if (data.map) {
        msgElement.classList.add("map-bubble");
        msgElement.appendChild(renderPlaceMap(data.map));
      }
      addThreadMessage(conversationId, "assistant", data.response, data.dictionary, data.weather, data.commons, data.translation, data.sports, data.portrait, data.videos, data.bible, data.map, data.compare);
      return;
    }
    throw new Error(data.error || "Backend returned no answer.");
  } catch (error) {
    console.error("e-Chat request failed:", error);
    msgElement.innerText = `The backend request failed: ${error.message}`;
    msgElement.classList.add("backend-error");
    msgElement.setAttribute("role", "alert");
    finishMessage(incomingMsgDiv);
    return;
  }
};
const emojiBtn = document.getElementById("emoji-btn");
const emojiPicker = document.getElementById("emoji-picker");
const emojiSearch = document.getElementById("emoji-search");
const emojiGrid = document.getElementById("emoji-grid");
const EMOJI_BOARD = [
  ["😀", "grinning smile happy"], ["😃", "smile happy"], ["😄", "smile laugh happy"],
  ["😁", "grin happy"], ["😆", "laugh happy"], ["😅", "sweat smile"],
  ["🤣", "rolling laugh"], ["😂", "joy tears laugh"], ["🙂", "slight smile"],
  ["🙃", "upside down"], ["😉", "wink"], ["😊", "blush smile"],
  ["😇", "angel innocent"], ["🥰", "love hearts"], ["😍", "heart eyes love"],
  ["🤩", "star struck"], ["😘", "kiss"], ["😗", "kissing"],
  ["😚", "kiss closed eyes"], ["😙", "kiss smile"], ["🥲", "tear smile"],
  ["😋", "yum tongue"], ["😛", "tongue"], ["😜", "wink tongue"],
  ["🤪", "zany"], ["😝", "squint tongue"], ["🤑", "money"],
  ["🤗", "hug"], ["🤭", "hand over mouth"], ["🤫", "shush quiet"],
  ["🤔", "thinking"], ["🤐", "zipper mouth"], ["🤨", "raised eyebrow"],
  ["😐", "neutral"], ["😑", "expressionless"], ["😶", "no mouth"],
  ["😏", "smirk"], ["😒", "unamused"], ["🙄", "eye roll"],
  ["😬", "grimace"], ["😮‍💨", "exhale sigh"], ["🤥", "lying"],
  ["😌", "relieved"], ["😔", "pensive sad"], ["😪", "sleepy"],
  ["🤤", "drool"], ["😴", "sleep"], ["😷", "mask"],
  ["🤒", "sick thermometer"], ["🤕", "hurt bandage"], ["🤢", "nausea"],
  ["🤮", "vomit"], ["🤧", "sneeze"], ["🥵", "hot"],
  ["🥶", "cold"], ["🥴", "woozy"], ["😵", "dizzy"],
  ["🤯", "mind blown"], ["🤠", "cowboy"], ["🥳", "party"],
  ["🥸", "disguise"], ["😎", "cool sunglasses"], ["🤓", "nerd"],
  ["🧐", "monocle"], ["😕", "confused"], ["😟", "worried"],
  ["🙁", "frown"], ["☹️", "sad frown"], ["😮", "surprised"],
  ["😯", "hushed"], ["😲", "astonished"], ["😳", "flushed"],
  ["🥺", "pleading"], ["😦", "frowning open"], ["😧", "anguished"],
  ["😨", "fear"], ["😰", "anxious sweat"], ["😥", "sad relieved"],
  ["😢", "cry"], ["😭", "sob cry"], ["😱", "scream fear"],
  ["😖", "confounded"], ["😣", "persevering"], ["😞", "disappointed"],
  ["😓", "downcast sweat"], ["😩", "weary"], ["😫", "tired"],
  ["🥱", "yawn"], ["😤", "triumph steam"], ["😡", "rage angry"],
  ["😠", "angry"], ["🤬", "cursing"], ["😈", "smiling devil"],
  ["👿", "angry devil"], ["💀", "skull"], ["☠️", "skull crossbones"],
  ["💩", "poop"], ["🤡", "clown"], ["👹", "ogre"],
  ["👺", "goblin"], ["👻", "ghost"], ["👽", "alien"],
  ["👾", "alien monster"], ["🤖", "robot"], ["😺", "grinning cat"],
  ["😸", "grinning cat smile"], ["😹", "cat joy"], ["😻", "heart eyes cat"],
  ["😼", "wry cat"], ["😽", "kissing cat"], ["🙀", "weary cat"],
  ["😿", "crying cat"], ["😾", "pouting cat"], ["🙈", "see no evil"],
  ["🙉", "hear no evil"], ["🙊", "speak no evil"], ["💋", "kiss mark"],
  ["💌", "love letter"], ["💘", "heart arrow"], ["💝", "heart ribbon"],
  ["💖", "sparkling heart"], ["💗", "growing heart"], ["💓", "beating heart"],
  ["💞", "revolving hearts"], ["💕", "two hearts"], ["💟", "heart decoration"],
  ["❣️", "heart exclamation"], ["💔", "broken heart"], ["❤️", "red heart"],
  ["🧡", "orange heart"], ["💛", "yellow heart"], ["💚", "green heart"],
  ["💙", "blue heart"], ["💜", "purple heart"], ["🖤", "black heart"],
  ["🤍", "white heart"], ["🤎", "brown heart"], ["💯", "hundred"],
  ["💢", "anger"], ["💥", "collision"], ["💫", "dizzy star"],
  ["💦", "sweat drops"], ["💨", "dash"], ["🕳️", "hole"],
  ["💣", "bomb"], ["💬", "speech balloon"], ["👁️‍🗨️", "eye speech"],
  ["🗨️", "left speech"], ["🗯️", "anger bubble"], ["💭", "thought balloon"],
  ["💤", "zzz sleep"], ["👋", "wave hand"], ["🤚", "raised back of hand"],
  ["🖐️", "hand fingers"], ["✋", "raised hand"], ["🖖", "vulcan"],
  ["👌", "ok hand"], ["🤌", "pinched fingers"], ["🤏", "pinch"],
  ["✌️", "victory peace"], ["🤞", "crossed fingers"], ["🤟", "love you gesture"],
  ["🤘", "rock horns"], ["🤙", "call me"], ["👈", "point left"],
  ["👉", "point right"], ["👆", "point up"], ["🖕", "middle finger"],
  ["👇", "point down"], ["☝️", "index up"], ["👍", "thumbs up"],
  ["👎", "thumbs down"], ["✊", "fist"], ["👊", "punch"],
  ["🤛", "left fist"], ["🤜", "right fist"], ["👏", "clap"],
  ["🙌", "raising hands"], ["👐", "open hands"], ["🤲", "palms up"],
  ["🤝", "handshake"], ["🙏", "pray thanks"], ["✍️", "writing hand"],
  ["💅", "nail polish"], ["🤳", "selfie"], ["💪", "muscle strong"],
  ["🦾", "mechanical arm"], ["🦿", "mechanical leg"], ["🦵", "leg"],
  ["🦶", "foot"], ["👂", "ear"], ["🦻", "ear hearing aid"],
  ["👃", "nose"], ["🧠", "brain"], ["🫀", "heart organ"],
  ["🫁", "lungs"], ["🦷", "tooth"], ["🦴", "bone"],
  ["👀", "eyes"], ["👁️", "eye"], ["👅", "tongue"],
  ["👄", "mouth"], ["👶", "baby"], ["🧒", "child"],
  ["👦", "boy"], ["👧", "girl"], ["🧑", "person"],
  ["👨", "man"], ["👩", "woman"], ["🧓", "older person"],
  ["👴", "old man"], ["👵", "old woman"], ["🐶", "dog"],
  ["🐱", "cat"], ["🐭", "mouse"], ["🐹", "hamster"],
  ["🐰", "rabbit"], ["🦊", "fox"], ["🐻", "bear"],
  ["🐼", "panda"], ["🐨", "koala"], ["🐯", "tiger"],
  ["🦁", "lion"], ["🐮", "cow"], ["🐷", "pig"],
  ["🐸", "frog"], ["🐵", "monkey"], ["🐔", "chicken"],
  ["🐧", "penguin"], ["🐦", "bird"], ["🐤", "chick"],
  ["🦆", "duck"], ["🦅", "eagle"], ["🦉", "owl"],
  ["🦇", "bat"], ["🐺", "wolf"], ["🐗", "boar"],
  ["🐴", "horse"], ["🦄", "unicorn"], ["🐝", "bee"],
  ["🐛", "bug"], ["🦋", "butterfly"], ["🐌", "snail"],
  ["🐞", "lady beetle"], ["🐜", "ant"], ["🦟", "mosquito"],
  ["🐢", "turtle"], ["🐍", "snake"], ["🦎", "lizard"],
  ["🦖", "t-rex"], ["🦕", "sauropod"], ["🐙", "octopus"],
  ["🦑", "squid"], ["🦐", "shrimp"], ["🦞", "lobster"],
  ["🦀", "crab"], ["🐡", "blowfish"], ["🐠", "tropical fish"],
  ["🐟", "fish"], ["🐬", "dolphin"], ["🐳", "whale"],
  ["🦈", "shark"], ["🐊", "crocodile"], ["🐅", "tiger"],
  ["🐆", "leopard"], ["🦓", "zebra"], ["🦍", "gorilla"],
  ["🐘", "elephant"], ["🦛", "hippo"], ["🦏", "rhino"],
  ["🐪", "camel"], ["🦒", "giraffe"], ["🦘", "kangaroo"],
  ["🐃", "water buffalo"], ["🐂", "ox"], ["🐄", "cow"],
  ["🐎", "horse race"], ["🐖", "pig"], ["🐏", "ram"],
  ["🐑", "sheep"], ["🐐", "goat"], ["🦌", "deer"],
  ["🐕", "dog"], ["🐩", "poodle"], ["🐈", "cat"],
  ["🐓", "rooster"], ["🦃", "turkey"], ["🦚", "peacock"],
  ["🦜", "parrot"], ["🦢", "swan"], ["🕊️", "dove"],
  ["🐇", "rabbit"], ["🦝", "raccoon"], ["🦨", "skunk"],
  ["🦡", "badger"], ["🦦", "otter"], ["🦥", "sloth"],
  ["🐁", "mouse"], ["🐀", "rat"], ["🐿️", "chipmunk"],
  ["🦔", "hedgehog"], ["🌵", "cactus"], ["🎄", "christmas tree"],
  ["🌲", "evergreen"], ["🌳", "tree"], ["🌴", "palm"],
  ["🌱", "seedling"], ["🌿", "herb"], ["☘️", "shamrock"],
  ["🍀", "clover"], ["🎍", "pine decoration"], ["🎋", "tanabata"],
  ["🍃", "leaves"], ["🍂", "fallen leaf"], ["🍁", "maple leaf"],
  ["🍄", "mushroom"], ["🌾", "rice"], ["💐", "bouquet"],
  ["🌷", "tulip"], ["🌹", "rose"], ["🥀", "wilted flower"],
  ["🌺", "hibiscus"], ["🌸", "cherry blossom"], ["🌼", "blossom"],
  ["🌻", "sunflower"], ["🌞", "sun face"], ["🌝", "full moon face"],
  ["🌛", "first quarter moon face"], ["🌜", "last quarter moon face"], ["🌚", "new moon face"],
  ["🌕", "full moon"], ["🌖", "waning gibbous"], ["🌗", "last quarter moon"],
  ["🌘", "waning crescent"], ["🌑", "new moon"], ["🌒", "waxing crescent"],
  ["🌓", "first quarter moon"], ["🌔", "waxing gibbous"], ["🌙", "crescent moon"],
  ["🌎", "earth americas"], ["🌍", "earth africa"], ["🌏", "earth asia"],
  ["🪐", "ringed planet"], ["💫", "dizzy"], ["⭐", "star"],
  ["🌟", "glowing star"], ["✨", "sparkles"], ["⚡", "lightning"],
  ["☄️", "comet"], ["💥", "boom"], ["🔥", "fire"],
  ["🌪️", "tornado"], ["🌈", "rainbow"], ["☀️", "sun"],
  ["🌤️", "sun small cloud"], ["⛅", "sun cloud"], ["🌥️", "sun behind cloud"],
  ["☁️", "cloud"], ["🌦️", "sun rain"], ["🌧️", "rain cloud"],
  ["⛈️", "thunder rain"], ["🌩️", "lightning cloud"], ["🌨️", "snow cloud"],
  ["❄️", "snowflake"], ["☃️", "snowman"], ["⛄", "snowman no snow"],
  ["🌬️", "wind"], ["💨", "dash wind"], ["💧", "droplet"],
  ["💦", "sweat"], ["☔", "umbrella rain"], ["☂️", "umbrella"],
  ["🌊", "wave ocean"], ["🌫️", "fog"], ["🍏", "green apple"],
  ["🍎", "red apple"], ["🍐", "pear"], ["🍊", "tangerine"],
  ["🍋", "lemon"], ["🍌", "banana"], ["🍉", "watermelon"],
  ["🍇", "grapes"], ["🍓", "strawberry"], ["🫐", "blueberries"],
  ["🍈", "melon"], ["🍒", "cherries"], ["🍑", "peach"],
  ["🥭", "mango"], ["🍍", "pineapple"], ["🥥", "coconut"],
  ["🥝", "kiwi"], ["🍅", "tomato"], ["🍆", "eggplant"],
  ["🥑", "avocado"], ["🥦", "broccoli"], ["🥬", "leafy green"],
  ["🥒", "cucumber"], ["🌶️", "hot pepper"], ["🫑", "bell pepper"],
  ["🌽", "corn"], ["🥕", "carrot"], ["🫒", "olive"],
  ["🧄", "garlic"], ["🧅", "onion"], ["🥔", "potato"],
  ["🍠", "sweet potato"], ["🥐", "croissant"], ["🥯", "bagel"],
  ["🍞", "bread"], ["🥖", "baguette"], ["🥨", "pretzel"],
  ["🧀", "cheese"], ["🥚", "egg"], ["🍳", "cooking egg"],
  ["🧈", "butter"], ["🥞", "pancakes"], ["🧇", "waffle"],
  ["🥓", "bacon"], ["🥩", "steak"], ["🍗", "poultry leg"],
  ["🍖", "meat bone"], ["🌭", "hot dog"], ["🍔", "burger"],
  ["🍟", "fries"], ["🍕", "pizza"], ["🫓", "flatbread"],
  ["🥪", "sandwich"], ["🥙", "stuffed flatbread"], ["🧆", "falafel"],
  ["🌮", "taco"], ["🌯", "burrito"], ["🫔", "tamale"],
  ["🥗", "salad"], ["🥘", "paella"], ["🫕", "fondue"],
  ["🥫", "canned food"], ["🍝", "spaghetti"], ["🍜", "ramen"],
  ["🍲", "stew"], ["🍛", "curry"], ["🍣", "sushi"],
  ["🍱", "bento"], ["🥟", "dumpling"], ["🦪", "oyster"],
  ["🍤", "fried shrimp"], ["🍙", "rice ball"], ["🍚", "cooked rice"],
  ["🍘", "rice cracker"], ["🍥", "fish cake"], ["🥠", "fortune cookie"],
  ["🥮", "moon cake"], ["🍢", "oden"], ["🍡", "dango"],
  ["🍧", "shaved ice"], ["🍨", "ice cream"], ["🍦", "soft ice cream"],
  ["🥧", "pie"], ["🧁", "cupcake"], ["🍰", "cake"],
  ["🎂", "birthday cake"], ["🍮", "custard"], ["🍭", "lollipop"],
  ["🍬", "candy"], ["🍫", "chocolate"], ["🍿", "popcorn"],
  ["🍩", "doughnut"], ["🍪", "cookie"], ["🌰", "chestnut"],
  ["🥜", "peanuts"], ["🍯", "honey"], ["🥛", "milk"],
  ["🍼", "baby bottle"], ["☕", "coffee"], ["🍵", "tea"],
  ["🧃", "juice"], ["🥤", "cup straw"], ["🧋", "bubble tea"],
  ["🍶", "sake"], ["🍺", "beer"], ["🍻", "beers"],
  ["🥂", "clinking glasses"], ["🍷", "wine"], ["🥃", "tumbler"],
  ["🍸", "cocktail"], ["🍹", "tropical drink"], ["🧉", "mate"],
  ["🍾", "champagne"], ["🧊", "ice"], ["🥄", "spoon"],
  ["🍴", "fork knife"], ["🍽️", "plate"], ["🥣", "bowl spoon"],
  ["🥡", "takeout"], ["🥢", "chopsticks"], ["🧂", "salt"],
  ["⚽", "soccer football"], ["🏀", "basketball"], ["🏈", "american football"],
  ["⚾", "baseball"], ["🥎", "softball"], ["🎾", "tennis"],
  ["🏐", "volleyball"], ["🏉", "rugby"], ["🥏", "flying disc"],
  ["🎱", "pool 8 ball"], ["🪀", "yo-yo"], ["🏓", "ping pong"],
  ["🏸", "badminton"], ["🏒", "ice hockey"], ["🏑", "field hockey"],
  ["🥍", "lacrosse"], ["🏏", "cricket"], ["🪃", "boomerang"],
  ["🥅", "goal net"], ["⛳", "golf"], ["🪁", "kite"],
  ["🏹", "bow arrow"], ["🎣", "fishing"], ["🤿", "diving"],
  ["🥊", "boxing"], ["🥋", "martial arts"], ["🎽", "running shirt"],
  ["🛹", "skateboard"], ["🛼", "roller skate"], ["🛷", "sled"],
  ["⛸️", "ice skate"], ["🥌", "curling"], ["🎿", "skis"],
  ["⛷️", "skier"], ["🏂", "snowboard"], ["🪂", "parachute"],
  ["🏋️", "weight lifter"], ["🤼", "wrestlers"], ["🤸", "cartwheel"],
  ["⛹️", "bouncing ball"], ["🤺", "fencing"], ["🤾", "handball"],
  ["🏌️", "golfing"], ["🏇", "horse racing"], ["🧘", "lotus yoga"],
  ["🏄", "surfing"], ["🏊", "swimming"], ["🤽", "water polo"],
  ["🚣", "rowing"], ["🧗", "climbing"], ["🚵", "mountain biking"],
  ["🚴", "biking"], ["🏆", "trophy"], ["🥇", "gold medal"],
  ["🥈", "silver medal"], ["🥉", "bronze medal"], ["🏅", "sports medal"],
  ["🎖️", "military medal"], ["🏵️", "rosette"], ["🎗️", "reminder ribbon"],
  ["🎫", "ticket"], ["🎟️", "admission tickets"], ["🎪", "circus"],
  ["🤹", "juggling"], ["🎭", "performing arts"], ["🩰", "ballet"],
  ["🎨", "art palette"], ["🎬", "clapper"], ["🎤", "microphone"],
  ["🎧", "headphones"], ["🎼", "musical score"], ["🎹", "piano"],
  ["🥁", "drum"], ["🪘", "long drum"], ["🎷", "saxophone"],
  ["🎺", "trumpet"], ["🎸", "guitar"], ["🪕", "banjo"],
  ["🎻", "violin"], ["🎲", "dice"], ["♟️", "chess"],
  ["🎯", "bullseye"], ["🎳", "bowling"], ["🎮", "video game"],
  ["🎰", "slot machine"], ["🧩", "puzzle"], ["🚗", "car"],
  ["🚕", "taxi"], ["🚙", "suv"], ["🚌", "bus"],
  ["🚎", "trolley"], ["🏎️", "race car"], ["🚓", "police car"],
  ["🚑", "ambulance"], ["🚒", "fire engine"], ["🚐", "minibus"],
  ["🛻", "pickup"], ["🚚", "truck"], ["🚛", "articulated lorry"],
  ["🚜", "tractor"], ["🛵", "scooter"], ["🏍️", "motorcycle"],
  ["🛺", "auto rickshaw"], ["🚲", "bicycle"], ["🛴", "kick scooter"],
  ["🚨", "police light"], ["🚔", "oncoming police"], ["🚍", "oncoming bus"],
  ["🚘", "oncoming car"], ["🚖", "oncoming taxi"], ["🚡", "aerial tram"],
  ["🚠", "mountain cable"], ["🚟", "suspension railway"], ["🚃", "railway car"],
  ["🚋", "tram car"], ["🚞", "mountain railway"], ["🚝", "monorail"],
  ["🚄", "high speed train"], ["🚅", "bullet train"], ["🚈", "light rail"],
  ["🚂", "locomotive"], ["🚆", "train"], ["🚇", "metro"],
  ["🚊", "tram"], ["🚉", "station"], ["✈️", "airplane"],
  ["🛫", "departure"], ["🛬", "arrival"], ["🛩️", "small airplane"],
  ["💺", "seat"], ["🛰️", "satellite"], ["🚀", "rocket"],
  ["🛸", "flying saucer"], ["🚁", "helicopter"], ["🛶", "canoe"],
  ["⛵", "sailboat"], ["🚤", "speedboat"], ["🛥️", "motor boat"],
  ["🛳️", "passenger ship"], ["⛴️", "ferry"], ["🚢", "ship"],
  ["⚓", "anchor"], ["⛽", "fuel"], ["🚧", "construction"],
  ["🚦", "traffic light"], ["🚥", "horizontal traffic light"], ["🗺️", "map"],
  ["🗿", "moai"], ["🗽", "statue of liberty"], ["🗼", "tokyo tower"],
  ["🏰", "castle"], ["🏯", "japanese castle"], ["🏟️", "stadium"],
  ["🎡", "ferris wheel"], ["🎢", "roller coaster"], ["🎠", "carousel"],
  ["⛲", "fountain"], ["⛱️", "umbrella ground"], ["🏖️", "beach"],
  ["🏝️", "desert island"], ["🏜️", "desert"], ["🌋", "volcano"],
  ["⛰️", "mountain"], ["🏔️", "snow mountain"], ["🗻", "mount fuji"],
  ["🏕️", "camping"], ["⛺", "tent"], ["🏠", "house"],
  ["🏡", "house garden"], ["🏘️", "houses"], ["🏚️", "derelict house"],
  ["🏗️", "building construction"], ["🏭", "factory"], ["🏢", "office"],
  ["🏬", "department store"], ["🏣", "japanese post"], ["🏤", "post office"],
  ["🏥", "hospital"], ["🏦", "bank"], ["🏨", "hotel"],
  ["🏪", "convenience store"], ["🏫", "school"], ["🏩", "love hotel"],
  ["💒", "wedding"], ["🏛️", "classical building"], ["⛪", "church"],
  ["🕌", "mosque"], ["🕍", "synagogue"], ["🛕", "hindu temple"],
  ["🕋", "kaaba"], ["⛩️", "shinto shrine"], ["🛤️", "railway track"],
  ["🛣️", "motorway"], ["🗾", "japan map"], ["🎑", "moon viewing"],
  ["🏞️", "national park"], ["🌅", "sunrise"], ["🌄", "sunrise mountains"],
  ["🌠", "shooting star"], ["🎇", "sparkler"], ["🎆", "fireworks"],
  ["🌇", "sunset"], ["🌆", "city dusk"], ["🏙️", "cityscape"],
  ["🌃", "night stars"], ["🌌", "milky way"], ["🌉", "bridge night"],
  ["🌁", "foggy"], ["⌚", "watch"], ["📱", "phone"],
  ["📲", "phone arrow"], ["💻", "laptop"], ["⌨️", "keyboard"],
  ["🖥️", "desktop"], ["🖨️", "printer"], ["🖱️", "computer mouse"],
  ["🖲️", "trackball"], ["🕹️", "joystick"], ["🗜️", "clamp"],
  ["💽", "minidisc"], ["💾", "floppy"], ["💿", "optical disk"],
  ["📀", "dvd"], ["📼", "videocassette"], ["📷", "camera"],
  ["📸", "camera flash"], ["📹", "video camera"], ["🎥", "movie camera"],
  ["📽️", "film projector"], ["🎞️", "film frames"], ["📞", "telephone receiver"],
  ["☎️", "telephone"], ["📟", "pager"], ["📠", "fax"],
  ["📺", "television"], ["📻", "radio"], ["🎙️", "studio mic"],
  ["🎚️", "level slider"], ["🎛️", "control knobs"], ["🧭", "compass"],
  ["⏱️", "stopwatch"], ["⏲️", "timer"], ["⏰", "alarm clock"],
  ["🕰️", "mantel clock"], ["⌛", "hourglass done"], ["⏳", "hourglass"],
  ["📡", "satellite antenna"], ["🔋", "battery"], ["🔌", "plug"],
  ["💡", "bulb idea"], ["🔦", "flashlight"], ["🕯️", "candle"],
  ["🪔", "diya lamp"], ["🧯", "extinguisher"], ["🛢️", "oil drum"],
  ["💸", "money wings"], ["💵", "dollar"], ["💴", "yen"],
  ["💶", "euro"], ["💷", "pound"], ["🪙", "coin"],
  ["💰", "money bag"], ["💳", "credit card"], ["💎", "gem"],
  ["⚖️", "balance scale"], ["🪜", "ladder"], ["🧰", "toolbox"],
  ["🪛", "screwdriver"], ["🔧", "wrench"], ["🔨", "hammer"],
  ["⚒️", "hammer pick"], ["🛠️", "hammer wrench"], ["⛏️", "pick"],
  ["🪚", "saw"], ["🔩", "nut bolt"], ["⚙️", "gear"],
  ["🪤", "mouse trap"], ["🧱", "brick"], ["⛓️", "chains"],
  ["🧲", "magnet"], ["🔫", "water pistol"], ["💣", "bomb"],
  ["🧨", "firecracker"], ["🪓", "axe"], ["🔪", "kitchen knife"],
  ["🗡️", "dagger"], ["⚔️", "crossed swords"], ["🛡️", "shield"],
  ["🚬", "cigarette"], ["⚰️", "coffin"], ["🪦", "headstone"],
  ["⚱️", "urn"], ["🏺", "amphora"], ["🔮", "crystal ball"],
  ["📿", "prayer beads"], ["🧿", "nazar"], ["💈", "barber"],
  ["⚗️", "alembic"], ["🔭", "telescope"], ["🔬", "microscope"],
  ["🕳️", "hole"], ["🩹", "bandage"], ["🩺", "stethoscope"],
  ["💊", "pill"], ["💉", "syringe"], ["🩸", "blood drop"],
  ["🧬", "dna"], ["🦠", "microbe"], ["🧫", "petri dish"],
  ["🧪", "test tube"], ["🌡️", "thermometer"], ["🧹", "broom"],
  ["🧺", "basket"], ["🧻", "toilet paper"], ["🚽", "toilet"],
  ["🚰", "potable water"], ["🚿", "shower"], ["🛁", "bathtub"],
  ["🛀", "bath"], ["🧼", "soap"], ["🪥", "toothbrush"],
  ["🪒", "razor"], ["🧽", "sponge"], ["🪣", "bucket"],
  ["🧴", "lotion"], ["🛎️", "bellhop"], ["🔑", "key"],
  ["🗝️", "old key"], ["🚪", "door"], ["🪑", "chair"],
  ["🛋️", "couch lamp"], ["🛏️", "bed"], ["🛌", "person bed"],
  ["🧸", "teddy bear"], ["🖼️", "framed picture"], ["🪞", "mirror"],
  ["🪟", "window"], ["🛍️", "shopping bags"], ["🛒", "cart"],
  ["🎁", "gift"], ["🎈", "balloon"], ["🎏", "carp streamer"],
  ["🎀", "ribbon"], ["🎊", "confetti ball"], ["🎉", "party popper"],
  ["🎎", "dolls"], ["🏮", "red lantern"], ["🎐", "wind chime"],
  ["🧧", "red envelope"], ["✉️", "envelope"], ["📩", "envelope arrow"],
  ["📨", "incoming envelope"], ["📧", "email"], ["💌", "love letter"],
  ["📥", "inbox"], ["📤", "outbox"], ["📦", "package"],
  ["🏷️", "label"], ["📪", "mailbox closed"], ["📫", "mailbox"],
  ["📬", "mailbox mail"], ["📭", "mailbox empty"], ["📮", "postbox"],
  ["📯", "postal horn"], ["📜", "scroll"], ["📃", "page curl"],
  ["📄", "page"], ["📑", "bookmark tabs"], ["🧾", "receipt"],
  ["📊", "bar chart"], ["📈", "chart up"], ["📉", "chart down"],
  ["🗒️", "spiral notepad"], ["🗓️", "spiral calendar"], ["📆", "tear calendar"],
  ["📅", "calendar"], ["🗑️", "wastebasket"], ["📇", "card index"],
  ["🗃️", "card file"], ["🗳️", "ballot"], ["🗄️", "file cabinet"],
  ["📋", "clipboard"], ["📁", "folder"], ["📂", "open folder"],
  ["🗂️", "card dividers"], ["🗞️", "rolled newspaper"], ["📰", "newspaper"],
  ["📓", "notebook"], ["📔", "notebook decorative"], ["📒", "ledger"],
  ["📕", "closed book"], ["📗", "green book"], ["📘", "blue book"],
  ["📙", "orange book"], ["📚", "books"], ["📖", "open book"],
  ["🔖", "bookmark"], ["🧷", "safety pin"], ["🔗", "link"],
  ["📎", "paperclip"], ["🖇️", "linked paperclips"], ["📐", "triangular ruler"],
  ["📏", "straight ruler"], ["🧮", "abacus"], ["📌", "pushpin"],
  ["📍", "round pushpin"], ["✂️", "scissors"], ["🖊️", "pen"],
  ["🖋️", "fountain pen"], ["✒️", "black nib"], ["🖌️", "paintbrush"],
  ["🖍️", "crayon"], ["📝", "memo pencil"], ["✏️", "pencil"],
  ["🔍", "magnifying left"], ["🔎", "magnifying right"], ["🔏", "lock pen"],
  ["🔐", "locked key"], ["🔒", "locked"], ["🔓", "unlocked"],
  ["❤️‍🔥", "heart on fire"], ["✅", "check"], ["❌", "cross"],
  ["⭕", "hollow circle"], ["❗", "exclamation"], ["❓", "question"],
  ["‼️", "double exclamation"], ["⁉️", "exclamation question"], ["💤", "sleep"],
  ["🎵", "music note"], ["🎶", "music notes"], ["➕", "plus"],
  ["➖", "minus"], ["➗", "divide"], ["✖️", "multiply"],
  ["♾️", "infinity"], ["💲", "dollar sign"], ["™️", "trademark"],
  ["©️", "copyright"], ["®️", "registered"], ["🔚", "end"],
  ["🔙", "back"], ["🔛", "on"], ["🔝", "top"],
  ["🔜", "soon"], ["☑️", "check box"], ["🔘", "radio button"],
  ["⚪", "white circle"], ["⚫", "black circle"], ["🔴", "red circle"],
  ["🔵", "blue circle"], ["🔺", "red triangle up"], ["🔻", "red triangle down"],
  ["🔸", "orange diamond"], ["🔹", "blue diamond"], ["🔶", "large orange diamond"],
  ["🔷", "large blue diamond"], ["🔳", "white square button"], ["🔲", "black square button"],
  ["▪️", "black small square"], ["▫️", "white small square"], ["◾", "black medium square"],
  ["◽", "white medium square"], ["◼️", "black medium square"], ["◻️", "white medium square"],
  ["🟥", "red square"], ["🟧", "orange square"], ["🟨", "yellow square"],
  ["🟩", "green square"], ["🟦", "blue square"], ["🟪", "purple square"],
  ["⬛", "black large square"], ["⬜", "white large square"], ["🔈", "speaker low"],
  ["🔇", "muted"], ["🔉", "speaker medium"], ["🔊", "speaker high"],
  ["🔔", "bell"], ["🔕", "bell slash"], ["📣", "megaphone"],
  ["📢", "loudspeaker"], ["💬", "speech"], ["💭", "thought"],
  ["♠️", "spade"], ["♥️", "heart suit"], ["♦️", "diamond suit"],
  ["♣️", "club suit"], ["🃏", "joker"], ["🎴", "flower cards"],
  ["🀄", "mahjong"], ["🕐", "one oclock"], ["🇺🇬", "uganda flag"],
  ["🏁", "chequered flag"], ["🚩", "triangular flag"], ["🎌", "crossed flags"],
  ["🏴", "black flag"], ["🏳️", "white flag"]
];

const closeEmojiPicker = () => {
  if (!emojiPicker || !emojiBtn) return;
  emojiPicker.classList.remove("is-open");
  emojiPicker.hidden = true;
  emojiBtn.setAttribute("aria-expanded", "false");
};

const placeEmojiPicker = () => {
  if (!emojiPicker || !emojiBtn) return;
  const rect = emojiBtn.getBoundingClientRect();
  const gap = 8;
  const spaceAbove = Math.max(0, rect.top - gap - 8);
  const spaceBelow = Math.max(0, window.innerHeight - rect.bottom - gap - 8);
  const openAbove = spaceAbove >= 160 || spaceAbove >= spaceBelow;
  const room = openAbove ? spaceAbove : spaceBelow;
  emojiPicker.style.maxHeight = `${Math.round(Math.max(140, Math.min(280, room)))}px`;
  const width = emojiPicker.offsetWidth || 292;
  const height = emojiPicker.offsetHeight || 280;
  const left = Math.min(
    Math.max(8, rect.right - width),
    window.innerWidth - width - 8
  );
  const top = openAbove ? rect.top - height - gap : rect.bottom + gap;
  emojiPicker.style.left = `${Math.round(left)}px`;
  emojiPicker.style.top = `${Math.round(Math.max(8, Math.min(top, window.innerHeight - height - 8)))}px`;
};

const insertEmoji = (emoji) => {
  if (!msgInput) return;
  const start = msgInput.selectionStart ?? msgInput.value.length;
  const end = msgInput.selectionEnd ?? msgInput.value.length;
  msgInput.value = `${msgInput.value.slice(0, start)}${emoji}${msgInput.value.slice(end)}`;
  const caret = start + emoji.length;
  msgInput.focus();
  msgInput.setSelectionRange(caret, caret);
  msgInput.dispatchEvent(new Event("input", { bubbles: true }));
};

const renderEmojiBoard = (query = "") => {
  if (!emojiGrid) return;
  const needle = query.trim().toLowerCase();
  const matches = EMOJI_BOARD.filter((item) => !needle || item[1].includes(needle) || item[0].includes(needle));
  emojiGrid.replaceChildren();
  if (!matches.length) {
    const empty = document.createElement("p");
    empty.className = "emoji-empty";
    empty.textContent = "No emoji found";
    emojiGrid.appendChild(empty);
    return;
  }
  matches.forEach(([emoji, name]) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "emoji-item";
    button.textContent = emoji;
    button.title = name;
    button.setAttribute("aria-label", name);
    button.addEventListener("click", () => insertEmoji(emoji));
    emojiGrid.appendChild(button);
  });
};

const openEmojiPicker = () => {
  if (!emojiPicker || !emojiBtn) return;
  if (emojiPicker.parentElement !== document.body) document.body.appendChild(emojiPicker);
  emojiPicker.hidden = false;
  emojiPicker.classList.add("is-open");
  emojiBtn.setAttribute("aria-expanded", "true");
  renderEmojiBoard(emojiSearch ? emojiSearch.value : "");
  placeEmojiPicker();
  emojiSearch?.focus();
};

if (emojiBtn && emojiPicker && emojiGrid) {
  emojiBtn.addEventListener("click", (event) => {
    event.preventDefault();
    event.stopPropagation();
    if (emojiPicker.classList.contains("is-open")) closeEmojiPicker();
    else openEmojiPicker();
  });
  emojiSearch?.addEventListener("input", () => {
    renderEmojiBoard(emojiSearch.value);
    placeEmojiPicker();
  });
  emojiSearch?.addEventListener("keydown", (event) => {
    if (event.key === "Enter") event.preventDefault();
  });
  emojiPicker.addEventListener("click", (event) => event.stopPropagation());
  document.addEventListener("click", (event) => {
    if (!emojiPicker.classList.contains("is-open")) return;
    if (event.target.closest("#emoji-picker, #emoji-btn")) return;
    closeEmojiPicker();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeEmojiPicker();
  });
  window.addEventListener("resize", () => {
    if (emojiPicker.classList.contains("is-open")) placeEmojiPicker();
  });
}

// Handle outgoing messages
const handleOutgoingMsg = (e) => {
  if (e) e.preventDefault();
  closeEmojiPicker();
  userData.message = msgInput.value.trim();
  if (!userData.message && !userData.file.data) return;
  const sentMessage = userData.message;
  const thread = ensureConversation(userData.message || "Image conversation");
  const conversationId = thread.id;
  addThreadMessage(conversationId, "user", userData.message || "Uploaded an image");

  // Display user's message
  let msgContent = `<div class="message-text">${escapeHtml(userData.message || "")}</div>`;
  if (userData.file.data) {
    msgContent += `<div class="uploaded-image"><img src="data:${userData.file.mime_type};base64,${userData.file.data}" alt="Uploaded Image"></div>`;
  }

  const outgoingMsgDiv = createMsgElement(msgContent, "user-message");
  eChatBody.insertBefore(outgoingMsgDiv, eChatBody.querySelector(".echat-footer"));
  eChatBody.scrollTo({ top: eChatBody.scrollHeight, behavior: "smooth" });

  // Always display thinking bot first
  const botContent = `
    <img class="bot-avatar" src="/static/images/artificial-intelligence.gif" alt="">
    <div class="message-text">
      <div class="thinking-indicator">
        <div class="dot"></div>
        <div class="dot"></div>
        <div class="dot"></div>
      </div>
    </div>`;
  const incomingMsgDiv = createMsgElement(botContent, "bot-message");
  eChatBody.insertBefore(incomingMsgDiv, eChatBody.querySelector(".echat-footer"));
  eChatBody.scrollTo({ top: eChatBody.scrollHeight, behavior: "smooth" });

  // Generate response after short delay
  setTimeout(() => {
    generateEchatResponse(incomingMsgDiv, conversationId, sentMessage);
  }, 500);

  msgInput.value = "";
  fileUploadWrapper.classList.remove("eFile-uploaded");
};
// --- Event Listeners ---
msgInput.addEventListener("keydown", (e) => {
  if (e.key !== "Enter" || e.isComposing) return;
  e.preventDefault();
  if (msgInput.value.trim()) handleOutgoingMsg(e);
});

sendMsgBtn.addEventListener("click", handleOutgoingMsg);
newConversationButton.addEventListener("click", startNewConversation);
document.querySelector("#memory-close").addEventListener("click", closeMemoryOnPhone);
memoryToggle.addEventListener("click", toggleMemory);
memorySearch.addEventListener("input", () => renderMemoryLinks(memorySearch.value));
document.querySelectorAll(".memory-filter").forEach((button) => {
  button.addEventListener("click", () => {
    memoryFilter = button.dataset.memoryFilter || "recent";
    document.querySelectorAll(".memory-filter").forEach((item) => {
      item.classList.toggle("is-on", item === button);
    });
    renderMemoryLinks(memorySearch.value);
  });
});
if (localStorage.getItem(SIDE_KEY) === "right") {
  appShell.classList.add("memory-right");
  memorySide.textContent = "Move left";
}
memorySide.addEventListener("click", () => {
  const onRight = appShell.classList.toggle("memory-right");
  localStorage.setItem(SIDE_KEY, onRight ? "right" : "left");
  memorySide.textContent = onRight ? "Move left" : "Move right";
});
document.addEventListener("click", (event) => {
  if (!event.target.closest(".memory-row")) closeMemoryMenus();
});
document.querySelector("#e-file-upload").addEventListener("click", () => eFile.click());

eFile.addEventListener("change", () => {
  const file = eFile.files[0];
  if (!file) return;
  const reader = new FileReader();
  reader.onload = (e) => {
    fileUploadWrapper.querySelector("img").src = e.target.result;
    fileUploadWrapper.classList.add("eFile-uploaded");
    const base64String = e.target.result.split(",")[1];
    userData.file = { data: base64String, mime_type: file.type };
    eFile.value = "";
  };
  reader.readAsDataURL(file);
});

const rememberWeather = (place, text, card) => {
  const threads = readThreads();
  threads.forEach((thread) => {
    (thread.messages || []).forEach((message) => {
      if (message.weather && message.weather.query === place) {
        message.weather = card;
        message.content = text;
      }
    });
  });
  saveThreads(threads);
};

const refreshWeatherCards = async () => {
  const cards = [...eChatBody.querySelectorAll(".weather-card[data-place]")];
  await Promise.all(cards.map(async (card) => {
    const place = card.dataset.place;
    try {
      const response = await fetch(`/weather?place=${encodeURIComponent(place)}`);
      if (!response.ok) return;
      const data = await response.json();
      if (!data.weather) return;
      const bubble = card.closest(".message-text");
      const fresh = renderWeather(data.weather);
      card.replaceWith(fresh);
      const line = bubble && bubble.childNodes[0];
      if (line && line.nodeType === Node.TEXT_NODE) {
        const named = line.textContent.match(/^(\s*[^,]{1,80}, )/);
        line.textContent = `${named ? named[1] : ""}${data.response}`;
      }
      rememberWeather(place, line && line.textContent ? line.textContent : data.response, data.weather);
    } catch (_error) {
      /* keep the card already on screen */
    }
  }));
};

migrateOldMemory();
const savedConversation = localStorage.getItem(ACTIVE_KEY);
if (savedConversation && readThreads().some((thread) => thread.id === savedConversation)) {
  openConversation(savedConversation);
}
setInterval(refreshWeatherCards, 60000);
refreshWeatherCards();
startNewConversation();

const zoomLayer = document.createElement("div");
zoomLayer.className = "image-zoom";
zoomLayer.hidden = true;
zoomLayer.innerHTML = `
  <button type="button" class="image-zoom-close" aria-label="Close">×</button>
  <img class="image-zoom-blur" alt="">
  <img class="image-zoom-photo" alt="">
`;
document.documentElement.appendChild(zoomLayer);

const openImageZoom = (src, alt) => {
  if (!src) return;
  zoomLayer.querySelector(".image-zoom-blur").src = src;
  const photo = zoomLayer.querySelector(".image-zoom-photo");
  photo.src = src;
  photo.alt = alt || "Expanded image";
  zoomLayer.hidden = false;
};

const closeImageZoom = () => {
  zoomLayer.hidden = true;
};

document.addEventListener("click", (event) => {
  const host = event.target.closest(".creator-photo, .uploaded-image, .commons-photo");
  if (!host) return;
  const image = host.tagName === "IMG" ? host : host.querySelector("img");
  if (!image) return;
  event.preventDefault();
  openImageZoom(image.currentSrc || image.src, image.alt);
}, true);

zoomLayer.addEventListener("click", (event) => {
  if (event.target.classList.contains("image-zoom-photo")) return;
  closeImageZoom();
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") closeImageZoom();
});

const fitMobileKeyboard = () => {
  const view = window.visualViewport;
  if (!view || window.innerWidth > 678) {
    document.documentElement.style.removeProperty("--kb");
    return;
  }
  const covered = Math.max(0, window.innerHeight - view.height - view.offsetTop);
  document.documentElement.style.setProperty("--kb", `${Math.round(covered)}px`);
};
if (window.visualViewport) {
  window.visualViewport.addEventListener("resize", fitMobileKeyboard);
  window.visualViewport.addEventListener("scroll", fitMobileKeyboard);
}
window.addEventListener("resize", fitMobileKeyboard);
msgInput?.addEventListener("focus", fitMobileKeyboard);
msgInput?.addEventListener("blur", () => {
  document.documentElement.style.removeProperty("--kb");
});
