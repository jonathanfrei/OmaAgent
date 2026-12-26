#!/usr/bin/env python3
"""OmaAgent - the Omarchy agents widget panel as a phone webapp.

Read-only display side, mirroring /usr/share/omarchy/shell/plugins/agents:
it reads the same per-agent JSON records omarchy-agent-usage-update writes
to ~/.local/state/omarchy/agents/usage/, applies the same filtering and
ordering as Main.qml (enabled + has data + has a subscription to show,
panel order.json, multi-account split), and serves them with the live
Omarchy theme colors from ~/.local/state/omarchy/current/theme/colors.toml.

Binds to 127.0.0.1 by default; put it on the tailnet with Tailscale Serve:
    tailscale serve --bg --https=8449 http://127.0.0.1:8795
"""
import json
import os
import re
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
PROVIDER_ICONS = ROOT / "assets" / "providers"
HOME = Path(os.environ.get("HOME", "/home/jfrei"))
STATE = Path(os.environ.get("XDG_STATE_HOME", HOME / ".local" / "state")) / "omarchy"
USAGE_DIR = STATE / "agents" / "usage"
ORDER_PATH = STATE / "agents" / "order.json"
THEME_NAME_PATH = STATE / "current" / "theme.name"
THEME_COLORS = STATE / "current" / "theme" / "colors.toml"
DEFAULT_AGENT_PATH = HOME / ".config" / "omarchy" / "defaults" / "agent"
# The widget records keep per-day tokens (recentDays) but only today's
# prompt/session totals, so OmaAgent accumulates those itself: every
# payload snapshots the day's totals here, and yesterday's last snapshot
# stands as that day's final count.
HISTORY_PATH = STATE / "omaagent" / "daily.json"
SHELL_JSON = HOME / ".config" / "omarchy" / "shell.json"

HOST = os.environ.get("OMAAGENT_HOST", "127.0.0.1")
PORT = int(os.environ.get("OMAAGENT_PORT", "8795"))

# ---------------------------------------------------------------- records


def read_json(path):
    try:
        return json.loads(Path(path).read_text())
    except Exception:
        return None


def num(v):
    try:
        n = float(v or 0)
    except (TypeError, ValueError):
        return 0
    return int(round(n)) if n == int(n) else n


def provider_enabled(pid):
    """Mirror Main.qml: enabled unless settings say otherwise (default on)."""
    data = read_json(SHELL_JSON) or {}
    for entry in data.get("plugins", []) or []:
        if entry.get("id") == "omarchy.agents":
            prov = (entry.get("providers") or {}).get(pid) or {}
            if prov.get("enabled") is False:
                return False
    return True


def has_data(r):
    if num(r.get("totalPrompts")) > 0 or num(r.get("totalSessions")) > 0:
        return True
    if num(r.get("activeDays")) > 0 or num(r.get("todayPrompts")) > 0:
        return True
    if num(r.get("todaySessions")) > 0 or r.get("limits") or r.get("accounts"):
        return True
    if r.get("balance") or r.get("spend"):
        return True
    return r.get("ready") is True and bool(r.get("tierLabel"))


def has_subscription(r):
    return bool(
        r.get("limits")
        or r.get("accounts")
        or r.get("balance")
        or r.get("spend")
        or r.get("tierLabel")
    )


# ------------------------------------------------------------ limit windows
# Normalization mirrors Panel.qml limitWindows()/windowTitle()/scopedPart().

def window_is_long(text):
    return any(s in text for s in ("week", "7-day", "seven", "month", "30-day"))


def window_title(label, title=""):
    if title:
        return title
    text = str(label or "").lower()
    if "month" in text:
        return "Monthly"
    if window_is_long(text):
        return "Weekly"
    if "session" in text or re.search(r"\d+\s*-?\s*h(?:our)?\b", text) or re.search(
        r"\d+\s*-?\s*m(?:in(?:ute)?s?)?\b", text
    ):
        return "Session"
    plain = re.sub(r"\s*\(.*\)\s*", "", str(label or "")).strip()
    return plain or "Limit"


def scoped_part(title):
    m = re.match(r"^(.+) (Session|Weekly|Monthly)$", title or "")
    return (m.group(1), m.group(2)) if m else None


def display_windows(limits, now_ms):
    windows = []
    for e in limits or []:
        percent = e.get("percent")
        try:
            percent = float(percent)
        except (TypeError, ValueError):
            continue
        if percent < 0:
            continue
        resets_at = str(e.get("resetsAt") or "")
        expired = False
        if resets_at:
            from datetime import datetime, timezone

            try:
                dt = datetime.fromisoformat(resets_at.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                expired = int(dt.timestamp() * 1000) <= now_ms
            except ValueError:
                expired = False
        windows.append(
            {
                "title": window_title(e.get("label", ""), e.get("title", "")),
                "percent": 0.0 if expired else max(0.0, min(1.0, percent)),
                "resetsAt": "" if expired else resets_at,
                "scoped": [],
            }
        )
    out, by_title = [], {}
    for w in windows:
        if scoped_part(w["title"]):
            continue
        out.append(w)
        by_title[w["title"]] = w
    for w in windows:
        part = scoped_part(w["title"])
        if not part:
            continue
        base = by_title.get(part[1])
        if base:
            base["scoped"].append(
                {"title": part[0], "percent": w["percent"], "resetsAt": w["resetsAt"]}
            )
        else:
            out.append(w)
    return out


def balance_value(raw):
    if not isinstance(raw, dict):
        return None
    remaining, funded = num(raw.get("remaining")), num(raw.get("funded"))
    if remaining is None or float(raw.get("remaining", -1)) < 0:
        return None
    return {
        "remaining": float(raw.get("remaining") or 0),
        "funded": float(funded) if funded and float(funded) > 0 else 0,
        "spent": max(0.0, float(raw.get("spent") or 0)),
        "currency": str(raw.get("currency") or "USD"),
        "estimated": raw.get("estimated") is True,
    }


def spend_value(raw):
    if not isinstance(raw, dict):
        return None
    try:
        amount = float(raw.get("amount"))
    except (TypeError, ValueError):
        return None
    if amount < 0:
        return None
    cap = raw.get("cap")
    try:
        cap = float(cap)
    except (TypeError, ValueError):
        cap = 0
    days = raw.get("days") if isinstance(raw.get("days"), list) else []
    return {
        "amount": amount,
        "cap": cap if cap > 0 else 0,
        "currency": str(raw.get("currency") or "USD"),
        "days": [max(0.0, float(d or 0)) for d in days],
        "through": str(raw.get("through") or ""),
        "utc": raw.get("utc") is True,
        "estimated": raw.get("estimated") is True,
    }


def _model_word(word):
    if word == "gpt":
        return "GPT"
    if word == "deepseek":
        return "DeepSeek"
    return word[:1].upper() + word[1:]


def friendly_model_name(model_id):
    """Port of Main.qml friendlyModelName: 'gpt-5.6-sol' -> 'GPT 5.6 Sol'."""
    if not model_id:
        return "Unknown model"
    name = re.sub(r"-\d{8}$", "", re.sub(r"^claude-", "", str(model_id)))
    words, version = [], []
    for part in name.split("-"):
        if part == "":
            continue
        if part[0].isdigit():
            version.append(part)
            continue
        if version:
            words.append(".".join(version))
            version = []
        words.append(_model_word(part))
    if version:
        words.append(".".join(version))
    return " ".join(words) if words else "Unknown model"


def top_model_from_usage(model_usage):
    """Most-used model by all-time tokens (the hero's byModel sum)."""
    totals = {}
    for mid, bucket in (model_usage or {}).items():
        if not isinstance(bucket, dict):
            continue
        total = sum(
            float(bucket.get(k) or 0)
            for k in ("inputTokens", "outputTokens", "cacheReadInputTokens", "cacheCreationInputTokens")
        )
        name = friendly_model_name(mid)
        totals[name] = totals.get(name, 0) + total
    if not totals:
        return None
    name = max(totals, key=totals.get)
    return {"name": name, "tokens": int(totals[name])} if totals[name] > 0 else None


def top_model_today(today_by_model):
    if not isinstance(today_by_model, dict) or not today_by_model:
        return None
    totals = {}
    for mid, count in today_by_model.items():
        try:
            count = float(count or 0)
        except (TypeError, ValueError):
            continue
        name = friendly_model_name(mid)
        totals[name] = totals.get(name, 0) + count
    if not totals:
        return None
    name = max(totals, key=totals.get)
    return {"name": name, "tokens": int(totals[name])} if totals[name] > 0 else None


def load_history():
    data = read_json(HISTORY_PATH)
    return data if isinstance(data, dict) else {}


def record_today(history, today_str, prompts, sessions):
    """Snapshot today's cumulative totals; prune to the last 90 days."""
    current = history.get(today_str)
    if current == {"prompts": prompts, "sessions": sessions}:
        return history
    history = dict(history)
    history[today_str] = {"prompts": prompts, "sessions": sessions}
    for old in sorted(history)[:-90]:
        del history[old]
    try:
        HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = HISTORY_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(history, indent=1, sort_keys=True) + "\n")
        tmp.replace(HISTORY_PATH)
    except Exception:
        pass
    return history


def line_for(record, now_ms, account=None):
    """One panel line: a provider, or one account when there are several."""
    line = {
        "providerId": str(record.get("id") or ""),
        "providerName": str(record.get("name") or record.get("id") or ""),
        "tierLabel": str(record.get("tierLabel") or ""),
        "accountName": str(record.get("accountName") or ""),
        "isDefault": False,
        "limits": display_windows(record.get("limits") or [], now_ms),
        "limitsStale": record.get("limitsStale") is True,
        "limitsFetchedAt": num(record.get("limitsFetchedAt")),
        "usageStatusText": str(record.get("usageStatusText") or ""),
        "authHelpText": str(record.get("authHelpText") or ""),
        "resetCredits": record.get("resetCredits") if isinstance(record.get("resetCredits"), dict) else None,
        "balance": balance_value(record.get("balance")),
        "spend": spend_value(record.get("spend")),
        "todayPrompts": num(record.get("todayPrompts")),
        "todaySessions": num(record.get("todaySessions")),
        "todayTotalTokens": num(record.get("todayTotalTokens")),
        "todayTopModel": top_model_today(record.get("todayTokensByModel")),
        "totalPrompts": num(record.get("totalPrompts")),
        "totalSessions": num(record.get("totalSessions")),
        "activeDays": num(record.get("activeDays")),
        "topModel": top_model_from_usage(record.get("modelUsage")),
        "account": None,
    }
    if account is not None:
        line.update(
            {
                "lineId": f"{line['providerId']}/{account.get('email') or account.get('id') or ''}",
                "accountName": str(account.get("label") or account.get("email") or ""),
                "tierLabel": str(account.get("plan") or ""),
                "limits": display_windows(account.get("limits") or [], now_ms),
                "limitsStale": account.get("stale") is True,
                "limitsFetchedAt": num(account.get("fetchedAt")),
                "usageStatusText": str(account.get("usageStatusText") or ""),
                "authHelpText": str(account.get("authHelpText") or ""),
                "resetCredits": account.get("resetCredits")
                if isinstance(account.get("resetCredits"), dict)
                else None,
                "balance": balance_value(account.get("balance")),
                "spend": spend_value(account.get("spend")),
                "account": {
                    "id": str(account.get("id") or ""),
                    "active": account.get("active") is True,
                },
            }
        )
    return line


def build_payload():
    now_ms = int(time.time() * 1000)
    try:
        order = read_json(ORDER_PATH) or []
    except Exception:
        order = []
    if not isinstance(order, list):
        order = []
    order = [str(x) for x in order]
    try:
        default_agent = DEFAULT_AGENT_PATH.read_text().strip()
    except Exception:
        default_agent = ""

    lines = []
    # Hero summary, mirroring Panel.qml summaryPhrases: aggregated over
    # every enabled provider with data (subscribed or local-history only),
    # recentDays messageCount is the day's tokens.
    agg = {"week": 0.0, "today": 0.0, "prompts": 0, "sessions": 0,
           "prompts_all_time": 0, "by_day": {}, "by_model": {}}
    if USAGE_DIR.is_dir():
        for path in sorted(USAGE_DIR.glob("*.json")):
            record = read_json(path)
            if not isinstance(record, dict) or not record.get("id"):
                continue
            pid = str(record["id"])
            if not provider_enabled(pid) or not has_data(record):
                continue
            for day in record.get("recentDays") or []:
                if not isinstance(day, dict):
                    continue
                tokens = float(day.get("messageCount") or 0)
                agg["week"] += tokens
                date = str(day.get("date") or "")
                if date:
                    agg["by_day"][date] = agg["by_day"].get(date, 0.0) + tokens
            agg["today"] += float(record.get("todayTotalTokens") or 0)
            agg["prompts_all_time"] += num(record.get("totalPrompts"))
            if record.get("hasPromptStats") is not False:
                agg["prompts"] += num(record.get("todayPrompts"))
                agg["sessions"] += num(record.get("todaySessions"))
            for mid, bucket in (record.get("modelUsage") or {}).items():
                if not isinstance(bucket, dict):
                    continue
                total = sum(
                    float(bucket.get(k) or 0)
                    for k in ("inputTokens", "outputTokens", "cacheReadInputTokens", "cacheCreationInputTokens")
                )
                name = friendly_model_name(mid)
                agg["by_model"][name] = agg["by_model"].get(name, 0.0) + total
            accounts = record.get("accounts") if isinstance(record.get("accounts"), list) else []
            if len(accounts) >= 2:
                pid_lines = [line_for(record, now_ms, a) for a in accounts if isinstance(a, dict)]
            elif has_subscription(record):
                pid_lines = [line_for(record, now_ms)]
            else:
                continue
            for line in pid_lines:
                active_account = not line["account"] or line["account"]["active"]
                line["isDefault"] = bool(
                    default_agent == pid and active_account and len(pid_lines) < 2
                ) or bool(
                    default_agent == pid
                    and line["account"]
                    and line["account"]["active"]
                )
                lines.append(line)

    def rank(line):
        lid = line.get("lineId") or line["providerId"]
        for key in (lid, line["providerId"]):
            if key in order:
                return order.index(key)
        return len(order)

    lines = [l for _, l in sorted(enumerate(lines), key=lambda t: (rank(t[1]), t[0]))]

    from datetime import date as _date

    today_str = _date.today().isoformat()
    history = record_today(load_history(), today_str, agg["prompts"], agg["sessions"])
    per_day = []
    for d in sorted(agg["by_day"])[-7:]:
        day_counts = history.get(d) or {}
        per_day.append(
            {
                "date": d,
                "tokens": int(agg["by_day"][d]),
                # Null until OmaAgent has recorded that day (see HISTORY_PATH).
                "prompts": day_counts.get("prompts"),
                "sessions": day_counts.get("sessions"),
            }
        )
    busiest = max(per_day, key=lambda d: d["tokens"], default=None)
    if busiest is not None and busiest["tokens"] <= 0:
        busiest = None
    top_model = None
    if agg["by_model"]:
        name = max(agg["by_model"], key=agg["by_model"].get)
        if agg["by_model"][name] > 0:
            top_model = {"name": name, "tokens": int(agg["by_model"][name])}
    summary = {
        "tokensToday": int(agg["today"]),
        "tokensThisWeek": int(agg["week"]),
        "promptsToday": agg["prompts"],
        "sessionsToday": agg["sessions"],
        "promptsAllTime": agg["prompts_all_time"],
        "mostUsedModel": top_model,
        "busiestDay": busiest,
        "perDay": per_day,
    }
    return {
        "generatedAt": now_ms,
        "promptsToday": agg["prompts"],
        "sessionsToday": agg["sessions"],
        "summary": summary,
        "defaultAgent": default_agent,
        "theme": read_theme(),
        "providers": lines,
    }


# ------------------------------------------------------------------- theme

COLOR_KEYS = [
    "background", "dark_background", "lighter_background", "foreground",
    "dark_foreground", "accent", "muted", "red", "yellow", "orange",
    "green", "cyan", "blue", "magenta",
]


def read_theme():
    """Live Omarchy theme: same colors.toml Commons.Color.loadColors reads.

    urgent is the theme's red, warning its yellow (Color.qml loadColors).
    """
    colors, mode = {}, "dark"
    try:
        text = THEME_COLORS.read_text()
    except Exception:
        text = ""
    for raw in text.splitlines():
        m = re.match(
            r'^\s*([A-Za-z0-9_-]+)\s*=\s*(?:"(#[0-9A-Fa-f]{6})"|\'(#[0-9A-Fa-f]{6})\'|(#[0-9A-Fa-f]{6}))',
            raw,
        )
        if m:
            colors[m.group(1)] = m.group(2) or m.group(3) or m.group(4)
            continue
        m = re.match(r'^\s*mode\s*=\s*"(\w+)"', raw)
        if m:
            mode = m.group(1)
    try:
        name = THEME_NAME_PATH.read_text().strip()
    except Exception:
        name = ""
    pick = {}
    for k in COLOR_KEYS:
        if k in colors:
            pick[k] = colors[k]
    pick.setdefault("background", "#101315")
    pick.setdefault("foreground", "#cacccc")
    pick.setdefault("accent", pick["foreground"])
    pick.setdefault("muted", pick.get("dark_foreground", pick["foreground"]))
    urgent = colors.get("red") or colors.get("color1") or "#a55555"
    warning = colors.get("yellow") or colors.get("color3") or "#c4a35a"
    return {"name": name, "mode": mode, "colors": pick, "urgent": urgent, "warning": warning}


# ------------------------------------------------------------------ server

_refresh_lock = threading.Lock()
_last_refresh = 0.0


def run_refresh():
    global _last_refresh
    with _refresh_lock:
        if time.time() - _last_refresh < 20:
            return False
        _last_refresh = time.time()

    def _run():
        try:
            subprocess.run(
                ["omarchy-agent-usage-update", "--force"],
                timeout=300,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True).start()
    return True


STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".webmanifest": "application/manifest+json",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
}


class Handler(BaseHTTPRequestHandler):
    server_version = "OmaAgent/1.0"

    def log_message(self, fmt, *args):
        pass

    def send_bytes(self, body, ctype, status=200, cache=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if cache:
            self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, obj, status=200):
        self.send_bytes(
            json.dumps(obj).encode(), "application/json; charset=utf-8", status,
            cache="no-store",
        )

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/api/usage":
            self.send_json(build_payload())
            return
        if path == "/healthz":
            self.send_bytes(b"ok", "text/plain; charset=utf-8", cache="no-store")
            return
        if path.startswith("/icons/provider/"):
            name = Path(path).name
            if name.endswith(".svg") and re.fullmatch(r"[a-z0-9-]+\.svg", name):
                f = PROVIDER_ICONS / name
                if f.is_file():
                    self.send_bytes(f.read_bytes(), "image/svg+xml", cache="public, max-age=86400")
                    return
            self.send_error(404)
            return
        if path == "/":
            path = "/index.html"
        target = (STATIC / path.lstrip("/")).resolve()
        if STATIC not in target.parents and target != STATIC:
            self.send_error(404)
            return
        if target.is_file():
            # The shell (and sw.js above all) must revalidate every launch:
            # an hour of HTTP cache on sw.js is how a homescreen app stays
            # on the old interface. Only icons get a long cache.
            shell = target.suffix in (".html", ".webmanifest", ".js", ".css")
            self.send_bytes(
                target.read_bytes(),
                STATIC_TYPES.get(target.suffix, "application/octet-stream"),
                cache="no-cache" if shell else "public, max-age=3600",
            )
            return
        self.send_error(404)

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path == "/api/refresh":
            started = run_refresh()
            self.send_json({"started": started}, status=202 if started else 200)
            return
        self.send_error(404)


def _nightly_loop():
    """Finalize the day's prompt/session snapshot once nightly (23:58).

    build_payload() snapshots today's totals on every request, and the
    app only requests on launch/resume/refresh — so this is the backstop
    that captures a day's final counts even if the app never opened.
    """
    import datetime

    while True:
        now = datetime.datetime.now()
        target = now.replace(hour=23, minute=58, second=0, microsecond=0)
        if target <= now:
            target += datetime.timedelta(days=1)
        time.sleep((target - now).total_seconds())
        try:
            build_payload()
        except Exception:
            pass


def main():
    threading.Thread(target=_nightly_loop, daemon=True).start()
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"OmaAgent listening on http://{HOST}:{PORT} (usage: {USAGE_DIR})", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
