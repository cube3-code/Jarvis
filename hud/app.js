/* J.A.R.V.I.S. HUD — WebSocket-Client und Darstellung */
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);

  const el = {
    body: document.body,
    link: $("link-state"),
    clock: $("clock"),
    state: $("state-label"),
    caption: $("caption"),
    heard: $("heard"),
    log: $("log"),
    panels: $("panels"),
    core: $("core"),
    coreGlow: $("core-glow"),
    waveform: $("waveform"),
    composer: $("composer"),
    input: $("composer-input"),
    ramDetail: $("ram-detail"),
    tempDetail: $("temp-detail"),
    diskDetail: $("disk-detail"),
    batteryRow: $("battery-row"),
    batteryDetail: $("battery-detail"),
  };

  const STATE_LABELS = {
    boot: "Start",
    idle: "Bereit",
    listening: "Höre zu",
    recognizing: "Verstehe",
    thinking: "Denke nach",
    searching: "Recherchiere",
    tool: "Arbeite",
    speaking: "Spreche",
    offline: "Getrennt",
  };

  /* ---------- Wellenform ---------- */

  const BAR_COUNT = 48;
  const bars = [];
  for (let i = 0; i < BAR_COUNT; i++) {
    const bar = document.createElement("span");
    bar.className = "wave-bar";
    el.waveform.appendChild(bar);
    bars.push(bar);
  }

  let level = 0;
  let targetLevel = 0;

  function animateWaveform() {
    // Sanft nachziehen, damit die Balken nicht flackern.
    level += (targetLevel - level) * 0.25;
    targetLevel *= 0.88;

    const mid = (BAR_COUNT - 1) / 2;
    for (let i = 0; i < BAR_COUNT; i++) {
      // Glockenform: in der Mitte am höchsten, plus etwas Rauschen.
      const falloff = 1 - Math.abs(i - mid) / mid;
      const noise = 0.55 + Math.random() * 0.45;
      const height = 3 + level * 42 * Math.pow(falloff, 1.6) * noise;
      bars[i].style.height = `${height.toFixed(1)}px`;
      bars[i].style.opacity = (0.35 + level * 0.6).toFixed(2);
    }

    if (el.core) {
      el.core.setAttribute("r", (46 + level * 16).toFixed(1));
    }
    if (el.coreGlow) {
      el.coreGlow.style.opacity = (0.6 + level * 0.4).toFixed(2);
    }
    requestAnimationFrame(animateWaveform);
  }
  requestAnimationFrame(animateWaveform);

  /* ---------- Uhr ---------- */

  function tickClock() {
    el.clock.textContent = new Date().toLocaleTimeString("de-DE", { hour12: false });
  }
  tickClock();
  setInterval(tickClock, 1000);

  /* ---------- Protokoll ---------- */

  function addLog(who, text, cls = "") {
    const li = document.createElement("li");
    if (cls) li.className = cls;
    const label = document.createElement("span");
    label.className = "who";
    label.textContent = who;
    li.appendChild(label);
    li.appendChild(document.createTextNode(text));
    el.log.appendChild(li);
    while (el.log.children.length > 60) el.log.removeChild(el.log.firstChild);
    el.log.scrollTop = el.log.scrollHeight;
  }

  /* ---------- Panels ---------- */

  // Sehr kleines, bewusst konservatives Markdown: alles wird escaped, nur
  // Liste, Code und Link werden anschließend als Elemente aufgebaut.
  function renderBody(raw) {
    const container = document.createElement("div");
    container.className = "panel-body";

    const lines = String(raw).split("\n");
    let list = null;

    const flushList = () => { if (list) { container.appendChild(list); list = null; } };

    for (const line of lines) {
      const trimmed = line.trim();
      if (!trimmed) { flushList(); continue; }

      if (/^[-*•]\s+/.test(trimmed)) {
        if (!list) list = document.createElement("ul");
        const li = document.createElement("li");
        appendInline(li, trimmed.replace(/^[-*•]\s+/, ""));
        list.appendChild(li);
        continue;
      }

      flushList();
      const p = document.createElement("p");
      appendInline(p, trimmed);
      container.appendChild(p);
    }
    flushList();
    return container;
  }

  const INLINE = /(`[^`]+`)|(\[[^\]]+\]\((https?:\/\/[^\s)]+)\))/g;

  function appendInline(parent, text) {
    let last = 0;
    for (const match of text.matchAll(INLINE)) {
      if (match.index > last) {
        parent.appendChild(document.createTextNode(text.slice(last, match.index)));
      }
      if (match[1]) {
        const code = document.createElement("code");
        code.textContent = match[1].slice(1, -1);
        parent.appendChild(code);
      } else if (match[2]) {
        const label = match[2].slice(1, match[2].indexOf("]"));
        const a = document.createElement("a");
        a.href = match[3];              // nur http/https durch die Regex
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        a.textContent = label;
        parent.appendChild(a);
      }
      last = match.index + match[0].length;
    }
    if (last < text.length) {
      parent.appendChild(document.createTextNode(text.slice(last)));
    }
  }

  function addPanel(title, body, accent) {
    const empty = el.panels.querySelector(".panels-empty");
    if (empty) empty.remove();

    const panel = document.createElement("article");
    panel.className = "panel";
    panel.dataset.accent = accent || "cyan";

    const h3 = document.createElement("h3");
    h3.textContent = title;
    panel.appendChild(h3);
    panel.appendChild(renderBody(body));

    el.panels.insertBefore(panel, el.panels.firstChild);
    while (el.panels.children.length > 8) el.panels.removeChild(el.panels.lastChild);
  }

  /* ---------- Telemetrie ---------- */

  const CIRCUMFERENCE = 2 * Math.PI * 42;

  function setGauge(metric, percent) {
    const gauge = document.querySelector(`.gauge[data-metric="${metric}"]`);
    if (!gauge) return;
    const value = Math.max(0, Math.min(100, Number(percent) || 0));
    gauge.querySelector(".gauge-value").style.strokeDashoffset =
      (CIRCUMFERENCE * (1 - value / 100)).toFixed(1);
    gauge.querySelector(".gauge-num").textContent = Math.round(value);
    gauge.dataset.warn = value >= 90 ? "crit" : value >= 70 ? "true" : "false";
  }

  function applyQuota(msg) {
    const row = document.getElementById("quota-row");
    const out = document.getElementById("quota-detail");
    if (!row || !out) return;
    const five = Number(msg.five_hour) || 0;
    const seven = Number(msg.seven_day) || 0;
    row.hidden = false;
    out.textContent = `${five.toFixed(0)} % / 5 h · ${seven.toFixed(0)} % / Woche`;
    // Ab 80 Prozent färbt sich die Zeile, ab 95 wird sie rot.
    out.dataset.level = five >= 95 || seven >= 95 ? "high"
      : five >= 80 || seven >= 80 ? "warn" : "ok";
  }

  function applyTelemetry(data) {
    setGauge("cpu", data.cpu);
    setGauge("ram", data.ram);
    if (data.ram_gb != null) {
      el.ramDetail.textContent = `${data.ram_gb} / ${data.ram_total_gb} GB`;
    }
    el.tempDetail.textContent = data.temp != null ? `${data.temp} °C` : "—";
    el.diskDetail.textContent = data.disk != null ? `${data.disk} % belegt` : "—";
    if (data.battery != null) {
      el.batteryRow.hidden = false;
      el.batteryDetail.textContent = `${data.battery} %${data.plugged ? " · Netz" : ""}`;
    }
  }

  /* ---------- Zustand ---------- */

  function setState(state, detail) {
    const key = state || "idle";
    el.body.dataset.state = key;
    el.state.textContent = detail || STATE_LABELS[key] || key;
  }

  /* ---------- WebSocket ---------- */

  let socket = null;
  let retryDelay = 1000;
  let replyBuffer = "";

  function connect() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    socket = new WebSocket(`${proto}//${location.host}/ws`);

    socket.addEventListener("open", () => {
      retryDelay = 1000;
      el.link.textContent = "Verbunden";
      el.link.className = "chip chip-on";
    });

    socket.addEventListener("close", () => {
      el.link.textContent = "Getrennt";
      el.link.className = "chip chip-off";
      setState("offline", "Getrennt");
      setTimeout(connect, retryDelay);
      retryDelay = Math.min(retryDelay * 1.7, 15000);
    });

    socket.addEventListener("message", (event) => {
      let msg;
      try { msg = JSON.parse(event.data); } catch { return; }
      handle(msg);
    });
  }

  function handle(msg) {
    switch (msg.kind) {
      case "state":
        setState(msg.state, msg.detail);
        break;
      case "level":
        targetLevel = Math.max(targetLevel, Number(msg.value) || 0);
        break;
      case "telemetry":
        applyTelemetry(msg);
        break;
      case "quota":
        applyQuota(msg);
        break;
      case "heard":
        el.heard.textContent = msg.addressed ? "" : `überhört: „${msg.text}"`;
        if (msg.addressed) {
          replyBuffer = "";
          el.caption.textContent = "";
          addLog("Du", msg.text, "me");
        }
        break;
      case "reply_delta":
        replyBuffer += msg.text;
        el.caption.textContent = replyBuffer;
        break;
      case "reply":
        if (msg.text) {
          el.caption.textContent = msg.text;
          addLog("Jarvis", msg.text);
        }
        break;
      case "panel":
        addPanel(msg.title, msg.body, msg.accent);
        break;
      case "notice":
        addLog("System", msg.text, "sys");
        break;
      default:
        break;
    }
  }

  function send(payload) {
    if (socket && socket.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify(payload));
    }
  }

  /* ---------- Bedienung ---------- */

  el.composer.addEventListener("submit", (event) => {
    event.preventDefault();
    const text = el.input.value.trim();
    if (!text) return;
    send({ action: "text", text });
    el.input.value = "";
  });

  $("btn-stop").addEventListener("click", () => send({ action: "stop" }));
  $("btn-reset").addEventListener("click", () => {
    send({ action: "reset" });
    el.panels.innerHTML = '<p class="panels-empty">Verlauf gelöscht.</p>';
    el.caption.textContent = "";
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      send({ action: "stop" });
    } else if (event.key === "/" && document.activeElement !== el.input) {
      event.preventDefault();
      el.input.focus();
    }
  });

  connect();
})();
