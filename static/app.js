"use strict";
/* OmaAgent frontend: renders /api/usage the way Panel.qml's CompactLimit
   rows do — meter fill = percent used, and both the percent and the time
   until reset (formatDuration) beside it, since the desktop hides the
   percent in a hover tooltip. The summary block shows all of the hero's
   rotating phrases at once, plus the 7-day token chart. */

const app = document.getElementById("app");
const promptsEl = document.getElementById("promptsToday");
const updatedEl = document.getElementById("updatedAt");
const themeNameEl = document.getElementById("themeName");
const heroRobot = document.getElementById("heroRobot");
const refreshBtn = document.getElementById("refreshBtn");

let payload = null;
let refreshing = false;

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}

/* Panel.qml formatDuration(): "2d 14h" / "2h 36m" / "18m" / "now" */
function formatDuration(ms) {
  if (!(ms > 0)) return "now";
  const minutes = Math.floor(ms / 60000);
  const hours = Math.floor(minutes / 60);
  const days = Math.floor(hours / 24);
  if (days > 0) return `${days}d ${hours % 24}h`;
  if (hours > 0) return `${hours}h ${minutes % 60}m`;
  return `${Math.max(1, minutes)}m`;
}

function resetTimeLeft(w, now) {
  if (!w.resetsAt) return "";
  const ms = new Date(w.resetsAt).getTime() - now;
  return isFinite(ms) && ms > 0 ? formatDuration(ms) : "";
}

/* Main.qml formatTokenCount(): 1 decimal, K/M/B suffixes */
function formatTokens(n) {
  if (!(n > 0)) return "0";
  if (n >= 1e9) return `${(n / 1e9).toFixed(1)}B`;
  if (n >= 1e6) return `${(n / 1e6).toFixed(1)}M`;
  if (n >= 1e3) return `${(n / 1e3).toFixed(1)}K`;
  return String(Math.round(n));
}

function fmtInt(n) {
  return Math.round(n || 0).toLocaleString();
}

function money(amount, currency) {
  const prefix = { USD: "$", EUR: "€", GBP: "£" }[currency] || `${currency} `;
  return prefix + amount.toFixed(2);
}

function providerIcon(p) {
  const mode = document.documentElement.dataset.mode || "dark";
  const light = mode === "light";
  const candidates = [
    `/icons/provider/${p.providerId}${light ? "-light" : ""}.svg`,
    `/icons/provider/${p.providerId}.svg`,
  ];
  const img = el("img", "provider-icon");
  img.alt = "";
  img.width = 24;
  img.height = 24;
  img.loading = "lazy";
  let i = 0;
  img.onerror = () => {
    i += 1;
    if (i < candidates.length) img.src = candidates[i];
    else {
      const span = el("span", "provider-icon-fallback", (p.providerName || "?").charAt(0));
      img.replaceWith(span);
    }
  };
  img.src = candidates[0];
  return img;
}

/* Both values, always: primary (percent, or a money amount) in the
   foreground, secondary (time left / share) dim beside it. */
function meterRow(label, percent, primary, secondary, alarming, scoped) {
  const row = el("div", "meter-row");
  const title = el("span", "meter-label", label);

  const track = el("div", "meter-track");
  track.setAttribute("role", "img");
  track.setAttribute("aria-label", `${label}: ${Math.round(percent * 100)}% used`);
  const fill = el("div", "meter-fill" + (alarming ? " alarming" : ""));
  fill.style.width = `${Math.max(0, Math.min(1, percent)) * 100}%`;
  track.appendChild(fill);
  for (const s of scoped || []) {
    const tick = el("div", "meter-tick" + (alarming ? " alarming" : ""));
    tick.style.left = `${Math.max(0, Math.min(1, s.percent)) * 100}%`;
    tick.title = `${s.title}: ${Math.round(s.percent * 100)}%`;
    track.appendChild(tick);
  }

  const value = el("span", "meter-value");
  value.appendChild(el("span", "meter-primary", primary));
  if (secondary) {
    value.appendChild(el("span", "meter-sep", " · "));
    value.appendChild(el("span", "meter-secondary", secondary));
  }
  row.append(title, track, value);
  return row;
}

function balanceText(b) {
  if (b.estimated) return `≈${money(b.remaining, b.currency)} left`;
  return `${money(b.remaining, b.currency)} left`;
}

function renderProvider(p, now) {
  const section = el("section", "provider");

  const head = el("div", "provider-head");
  head.appendChild(providerIcon(p));
  head.appendChild(el("span", "provider-name", p.providerName));
  const plan = p.tierLabel && p.tierLabel !== p.providerName ? p.tierLabel : "";
  // The panel names a line "Provider Plan"; the account/email only
  // distinguishes split multi-account lines (and is a hover tooltip there).
  const sub = (p.account ? [p.accountName, plan] : [plan]).filter(Boolean).join(" · ");
  if (sub) head.appendChild(el("span", "provider-plan", sub));
  if (p.isDefault) {
    const star = el("span", "provider-star", "★");
    star.title = "Default agent";
    head.appendChild(star);
  }
  section.appendChild(head);

  for (const w of p.limits || []) {
    const alarming = w.percent >= 0.9;
    section.appendChild(meterRow(
      w.title, w.percent,
      `${Math.round(w.percent * 100)}%`, resetTimeLeft(w, now),
      alarming, w.scoped,
    ));
  }

  if (p.balance && p.balance.funded > 0) {
    const spent = Math.max(0, Math.min(1, p.balance.spent / p.balance.funded));
    const leftPct = Math.round((p.balance.remaining / p.balance.funded) * 100);
    section.appendChild(
      meterRow("Balance", spent, balanceText(p.balance), `${leftPct}% left`,
        p.balance.remaining / p.balance.funded <= 0.1, []),
    );
  } else if (p.balance) {
    section.appendChild(meterRow("Balance", 0, balanceText(p.balance), "", false, []));
  }

  if (p.spend && !p.balance) {
    if (p.spend.cap > 0) {
      const ratio = Math.max(0, Math.min(1, p.spend.amount / p.spend.cap));
      const text = `${p.spend.estimated ? "≈" : ""}${money(p.spend.amount, p.spend.currency)} of ${money(p.spend.cap, p.spend.currency)}`;
      section.appendChild(meterRow("Monthly spend", ratio, text, `${Math.round(ratio * 100)}%`, ratio >= 0.9, []));
    } else if (p.spend.days && p.spend.days.length) {
      section.appendChild(el("p", "note-line",
        `${p.spend.estimated ? "≈" : ""}${money(p.spend.amount, p.spend.currency)} spent · 30 days`));
      const bars = el("div", "spend-bars");
      const max = Math.max(...p.spend.days, 0.01);
      p.spend.days.forEach((d, i) => {
        const bar = el("div", "spend-bar" + (d > 0 ? " spent" : "") +
          (i === p.spend.days.length - 1 ? " today" : ""));
        bar.style.height = `${Math.max(8, (d / max) * 100)}%`;
        bars.appendChild(bar);
      });
      section.appendChild(bars);
    }
  }

  /* Local usage for this provider (record stats the desktop folds into
     the hero rotation): today first, then the all-time line. Split
     account lines share one record's stats, so only the active one
     carries them. */
  const showStats = !p.account || p.account.active;
  if (showStats) {
    const todayParts = [];
    if (p.todayTotalTokens > 0) {
      todayParts.push(`${formatTokens(p.todayTotalTokens)} tokens${p.todayTopModel ? ` · ${p.todayTopModel.name}` : ""}`);
    }
    if (p.todayPrompts > 0) todayParts.push(`${fmtInt(p.todayPrompts)} prompt${p.todayPrompts === 1 ? "" : "s"}`);
    if (p.todaySessions > 0) todayParts.push(`${fmtInt(p.todaySessions)} session${p.todaySessions === 1 ? "" : "s"}`);
    if (todayParts.length) {
      section.appendChild(el("p", "stats-line", `Today · ${todayParts.join(" · ")}`));
    }
    const allParts = [];
    if (p.totalPrompts > 0) allParts.push(`${fmtInt(p.totalPrompts)} prompts`);
    if (p.totalSessions > 0) allParts.push(`${fmtInt(p.totalSessions)} sessions`);
    if (p.activeDays > 0) allParts.push(`${fmtInt(p.activeDays)} active days`);
    if (allParts.length) {
      section.appendChild(el("p", "stats-line", `All-time · ${allParts.join(" · ")}`));
    }
    if (p.topModel && p.topModel.tokens > 0) {
      section.appendChild(el("p", "stats-line",
        `Most used · ${p.topModel.name} · ${formatTokens(p.topModel.tokens)} tokens`));
    }
  }

  if (p.resetCredits && p.resetCredits.available > 0) {
    const count = p.resetCredits.available;
    const expires = p.resetCredits.nextExpiresAt
      ? new Date(p.resetCredits.nextExpiresAt).getTime() - now
      : 0;
    const text = expires > 0
      ? `${count} free reset${count === 1 ? "" : "s"} · next expires in ${formatDuration(expires)}`
      : `${count} free reset${count === 1 ? "" : "s"} available`;
    section.appendChild(el("p", "note-line", text));
  }

  const status = (p.usageStatusText || "").trim();
  if (status && !(p.limits && p.limits.length)) {
    section.appendChild(el("p", "status-line", status));
  } else if (status && p.limitsStale) {
    section.appendChild(el("p", "status-line", status));
  }
  return section;
}

function statTile(value, label, wide) {
  const tile = el("div", "stat" + (wide ? " stat-wide" : ""));
  tile.appendChild(el("div", "stat-value", value));
  tile.appendChild(el("div", "stat-label", label));
  return tile;
}

function dayDate(dateStr) {
  return new Date(`${dateStr}T12:00:00`);
}

/* The widget hero phrases, all at once instead of rotating: tokens
   today/week, prompts + sessions today, most-used model, busiest day,
   plus the 7-day token chart behind the "this week" total. */
function renderSummary(s) {
  const section = el("section", "summary");
  const grid = el("div", "stat-grid");
  const any = (s.tokensToday > 0 || s.tokensThisWeek > 0 || s.promptsToday > 0 ||
    s.sessionsToday > 0 || s.mostUsedModel || s.busiestDay);
  if (any) {
    if (s.tokensToday > 0) grid.appendChild(statTile(formatTokens(s.tokensToday), "Tokens today"));
    if (s.tokensThisWeek > 0) grid.appendChild(statTile(formatTokens(s.tokensThisWeek), "Tokens this week"));
    if (s.sessionsToday > 0) {
      grid.appendChild(statTile(fmtInt(s.sessionsToday),
        `Session${s.sessionsToday === 1 ? "" : "s"} today`));
    }
    /* Prompts today is already the hero sub-line; this tile carries the
       all-time total instead. */
    if (s.promptsAllTime > 0) {
      grid.appendChild(statTile(fmtInt(s.promptsAllTime), "Prompts all-time"));
    }
    if (s.busiestDay) {
      const d = dayDate(s.busiestDay.date);
      const when = isNaN(d) ? s.busiestDay.date
        : d.toLocaleDateString(undefined, { weekday: "long" });
      const sub = isNaN(d) ? "" : ` · ${d.toLocaleDateString(undefined, { month: "short", day: "numeric" })}`;
      grid.appendChild(statTile(when, `Busiest day${sub} · ${formatTokens(s.busiestDay.tokens)}`, true));
    }
    if (s.mostUsedModel) {
      grid.appendChild(statTile(s.mostUsedModel.name,
        `Most used model · ${formatTokens(s.mostUsedModel.tokens)} tokens all-time`, true));
    }
    section.appendChild(grid);
  }

  if (s.perDay && s.perDay.length) {
    section.appendChild(dayChart("Tokens · last 7 days", s.perDay, "tokens", formatTokens, "tokens"));
    section.appendChild(dayChart("Prompts · last 7 days", s.perDay, "prompts", fmtInt, "prompts"));
    section.appendChild(dayChart("Sessions · last 7 days", s.perDay, "sessions", fmtInt, "sessions"));
  }
  return section;
}

/* One 7-day bar chart. A null value (prompts/sessions before OmaAgent
   started recording daily counts) renders as a faint stub. */
function dayChart(title, perDay, key, formatValue, unit) {
  const chart = el("div", "week-chart");
  chart.appendChild(el("div", "week-chart-title", title));
  const bars = el("div", "day-bars");
  const values = perDay.map((d) => (typeof d[key] === "number" ? d[key] : null));
  const max = Math.max(...values.filter((v) => v !== null), 1);
  const busiestIdx = values.indexOf(Math.max(...values.filter((v) => v !== null), -1));
  const todayDate = perDay[perDay.length - 1].date;
  perDay.forEach((day, i) => {
    const value = values[i];
    const col = el("div", "day-col");
    const bar = el("div", "day-bar" +
      (value === null ? " missing" : "") +
      (i === busiestIdx && value !== null && value > 0 ? " busiest" : "") +
      (day.date === todayDate ? " today" : ""));
    bar.style.height = `${value ? Math.max(10, (value / max) * 100) : 4}%`;
    const when = dayDate(day.date).toLocaleDateString(undefined,
      { weekday: "short", month: "short", day: "numeric" });
    bar.title = value === null
      ? `${when} · not recorded yet`
      : `${when} · ${formatValue(value)} ${unit}`;
    col.appendChild(bar);
    const d = dayDate(day.date);
    col.appendChild(el("span", "day-label",
      isNaN(d) ? "" : d.toLocaleDateString(undefined, { weekday: "narrow" })));
    bars.appendChild(col);
  });
  chart.appendChild(bars);
  return chart;
}

function applyTheme(theme) {
  const root = document.documentElement;
  const c = theme.colors || {};
  const set = (name, value) => { if (value) root.style.setProperty(name, value); };
  set("--bg", c.background);
  set("--fg", c.foreground);
  set("--accent", c.accent);
  set("--urgent", theme.urgent);
  set("--warning", theme.warning);
  set("--muted", c.muted);
  root.dataset.mode = theme.mode === "light" ? "light" : "dark";
  document.getElementById("themeColor").setAttribute("content", c.background || "#0b0401");
  heroRobot.src = theme.mode === "light" ? "icons/robot-dark.png" : "icons/robot-light.png";
  themeNameEl.textContent = theme.name ? `${theme.name} · v5` : "v5";
}

function render() {
  if (!payload) return;
  const now = Date.now();
  applyTheme(payload.theme);
  promptsEl.textContent = `${payload.promptsToday ?? 0} prompt${payload.promptsToday === 1 ? "" : "s"} today`;
  app.replaceChildren();
  if (payload.summary) app.appendChild(renderSummary(payload.summary));
  if (!payload.providers || payload.providers.length === 0) {
    app.appendChild(el("p", "empty", "No agents report usage yet."));
    return;
  }
  for (const p of payload.providers) app.appendChild(renderProvider(p, now));

  const fetched = [...payload.providers]
    .map((p) => p.limitsFetchedAt || 0)
    .filter(Boolean)
    .sort((a, b) => b - a)[0];
  updatedEl.textContent = fetched
    ? `updated ${formatDuration(now - fetched)} ago`
    : "local records";
}

let loadAttempts = 0;

async function load() {
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 12000);
    let res;
    try {
      res = await fetch("/api/usage", { cache: "no-store", signal: controller.signal });
    } finally {
      clearTimeout(timer);
    }
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    payload = await res.json();
    loadAttempts = 0;
    render();
  } catch (err) {
    loadAttempts += 1;
    if (loadAttempts <= 3 && !document.hidden) {
      setTimeout(load, 2500);
    } else if (!payload) {
      app.replaceChildren();
      app.appendChild(el("p", "error",
        "Couldn’t load usage. Is OmaAgent running on the Omarchy box? Pull the refresh button to retry."));
    }
  }
}

refreshBtn.addEventListener("click", async () => {
  if (refreshing) return;
  refreshing = true;
  refreshBtn.classList.add("spinning");
  try {
    await fetch("/api/refresh", { method: "POST" });
  } catch (e) { /* still poll below */ }
  await new Promise((r) => setTimeout(r, 4000));
  await load();
  refreshing = false;
  refreshBtn.classList.remove("spinning");
});

/* No background polling: fetch on launch, on resume, and on the refresh
   button (visibilitychange + the button below). While the app sits open,
   re-render the already-fetched payload once a minute so time-left
   counts stay honest — that touches neither the network nor the server's
   daily snapshot, which the server also finalizes once nightly. */
setInterval(() => { if (!document.hidden && payload) render(); }, 60000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });

if ("serviceWorker" in navigator) {
  const hadController = !!navigator.serviceWorker.controller;
  navigator.serviceWorker
    .register("/sw.js", { updateViaCache: "none" })
    .then((reg) => reg.update())
    .catch(() => {});
  /* A new worker taking over mid-session means this page is the old
     shell: reload once into the new one instead of running stale. */
  let reloading = false;
  navigator.serviceWorker.addEventListener("controllerchange", () => {
    if (hadController && !reloading) {
      reloading = true;
      window.location.reload();
    }
  });
}
load();
