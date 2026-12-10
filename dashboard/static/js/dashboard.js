(() => {
  const POLL_INTERVAL_MS = 1000;
  const FETCH_TIMEOUT_MS = 8000;
  const SEARCH_DEBOUNCE_MS = 250;

  const state = {
    activeView: "turmeric",
    latestScan: null,
    previousScan: null,
    stats: null,
    autoPollEnabled: true,
    pollTimerId: null,
    searchTimerId: null,
    activeController: null,
    activeTrigger: null,
    requestSeq: 0,
    lastAppliedSeq: 0,
    lastRenderedRowId: 0,
    lastRefreshedAt: null,
    isRefreshing: false,

    // Calibration & Recognition state
    calibrationSessionId: "cal_session_01",
    userPinnedSession: false,
    calibrationBuffer: [],
    autoCaptureEnabled: false,
    lastCapturedScanId: null,
    autoLogRecognition: false,
    lastAutoLoggedScanId: null,
    calibrationSessions: [],
    activeCalibration: null,
  };

  function formatChannelVal(val) {
    const num = Number(val);
    if (!Number.isFinite(num)) return "—";
    return Number.isInteger(num) ? String(num) : num.toFixed(1);
  }

  function formatTimestamp(isoStr) {
    if (!isoStr) return "—";
    const parsed = new Date(isoStr);
    if (Number.isNaN(parsed.getTime())) return isoStr;
    return parsed.toLocaleString();
  }

  function pillClassForStatus(statusText) {
    const s = String(statusText || "").toUpperCase();
    if (["ONLINE", "CONNECTED", "RUNNING", "HEALTHY"].includes(s)) return "ok";
    if (["SIMULATION", "CONNECTING", "STALE", "RUNNING_RECONNECTING"].includes(s)) return "warn";
    return "err";
  }

  function updatePill(pillId, textId, statusValue) {
    const pill = document.getElementById(pillId);
    const label = document.getElementById(textId);
    if (!pill || !label) return;
    pill.classList.remove("ok", "warn", "err");
    pill.classList.add(pillClassForStatus(statusValue));
    label.textContent = statusValue || "UNKNOWN";
  }

  function setLoadingState(loading) {
    state.isRefreshing = loading;
    const btn = document.getElementById("refresh-btn");
    const spinner = document.getElementById("refresh-spinner");
    const label = document.getElementById("refresh-label");
    if (!btn || !spinner || !label) return;
    btn.disabled = loading;
    btn.classList.toggle("is-loading", loading);
    spinner.hidden = !loading;
    label.textContent = loading ? "Refreshing..." : "Refresh";
  }

  function showErrorBanner(message) {
    const banner = document.getElementById("api-error-banner");
    const msgEl = document.getElementById("api-error-message");
    if (!banner || !msgEl) return;
    msgEl.textContent = message;
    banner.hidden = false;
  }

  function hideErrorBanner() {
    const banner = document.getElementById("api-error-banner");
    if (banner) banner.hidden = true;
  }

  function markBackendUnavailable(reasonText) {
    updatePill("pill-esp32", "status-esp32", "UNKNOWN");
    updatePill("pill-mqtt", "status-mqtt", "UNKNOWN");
    updatePill("pill-receiver", "status-receiver", "UNKNOWN");

    document.getElementById("diag-esp32-state").textContent = "UNKNOWN";
    document.getElementById("diag-esp32-detail").textContent = "Backend API unreachable";
    document.getElementById("diag-mqtt-state").textContent = "UNKNOWN";
    document.getElementById("diag-mqtt-detail").textContent = reasonText;
    document.getElementById("diag-rx-state").textContent = "UNKNOWN";
    document.getElementById("diag-rx-detail").textContent = "Backend API unreachable";
    document.getElementById("diag-db-state").textContent = "UNREACHABLE";
  }

  function switchView(viewName) {
    const valid = ["turmeric", "calibration", "recognition"];
    const target = valid.includes(viewName) ? viewName : "turmeric";
    state.activeView = target;

    valid.forEach((v) => {
      const section = document.getElementById(`view-${v}`);
      const tab = document.getElementById(`tab-${v}`);
      if (section) section.hidden = v !== target;
      if (tab) tab.classList.toggle("is-active", v === target);
    });

    if (target === "turmeric") {
      drawBarChart();
      drawTrendChart();
    } else if (target === "calibration") {
      refreshCalibrationView();
    } else if (target === "recognition") {
      refreshRecognitionView();
    }
  }

  function renderStatus(data) {
    document.getElementById("overview-total-scans").textContent = String(data.total_scans ?? 0);
    document.getElementById("overview-latest-time").textContent = formatTimestamp(data.latest_scan_time);

    const c = data.components || {};
    const esp32 = c.esp32 || {};
    const mqtt = c.mqtt_broker || {};
    const rx = c.python_receiver || {};
    const db = c.database || {};
    const ml = c.ml_model || {};

    updatePill("pill-esp32", "status-esp32", esp32.status);
    updatePill("pill-mqtt", "status-mqtt", mqtt.status);
    updatePill("pill-receiver", "status-receiver", rx.status);

    document.getElementById("diag-esp32-state").textContent = esp32.status || "UNKNOWN";
    document.getElementById("diag-esp32-detail").textContent = esp32.detail || "No updates yet";
    document.getElementById("diag-esp32-time").textContent = formatTimestamp(esp32.updated_at);

    document.getElementById("diag-mqtt-state").textContent = mqtt.status || "DISCONNECTED";
    document.getElementById("diag-mqtt-detail").textContent = mqtt.detail || "—";
    document.getElementById("diag-mqtt-host").textContent = `${mqtt.host || "—"}:${mqtt.port || 8883} (TLS)`;

    document.getElementById("diag-rx-state").textContent = rx.status || "STOPPED";
    document.getElementById("diag-rx-detail").textContent = rx.detail || "—";
    document.getElementById("diag-rx-time").textContent = formatTimestamp(rx.updated_at);

    document.getElementById("diag-db-state").textContent = db.status || "UNKNOWN";
    document.getElementById("diag-db-detail").textContent = `Stored scans: ${db.total_scans ?? 0}`;
    document.getElementById("diag-db-path").textContent = db.db_path || "—";

    document.getElementById("diag-ml-state").textContent = ml.loaded ? "READY" : "MISSING";
    document.getElementById("diag-ml-detail").textContent = ml.loaded
      ? `${ml.model_type} (k=${ml.n_neighbors}, mode=${ml.dataset_mode})`
      : (ml.error || "Run train_knn.py to generate model");
    document.getElementById("diag-ml-meta").textContent = ml.validation_status || "NOT_LAB_VALIDATED";
  }

  function renderNormalizedSwatch(scan) {
    const swatch = document.getElementById("color-swatch");
    const hexLabel = document.getElementById("swatch-hex");
    if (!scan) {
      swatch.style.background = "#111827";
      hexLabel.textContent = "#000000";
      return;
    }
    const maxCh = Math.max(Number(scan.red), Number(scan.green), Number(scan.blue), 1);
    const r = Math.min(255, Math.max(0, Math.round((Number(scan.red) / maxCh) * 230)));
    const g = Math.min(255, Math.max(0, Math.round((Number(scan.green) / maxCh) * 230)));
    const b = Math.min(255, Math.max(0, Math.round((Number(scan.blue) / maxCh) * 230)));
    const hex = "#" + [r, g, b].map((v) => v.toString(16).padStart(2, "0")).join("");
    swatch.style.background = `rgb(${r}, ${g}, ${b})`;
    hexLabel.textContent = `${hex} (scaled from R:${scan.red} G:${scan.green} B:${scan.blue})`;
  }

  function renderLatestScan(payload) {
    const incomingRowId = Number(payload.latest_row_id ?? (payload.scan ? payload.scan.id : 0) ?? 0);
    state.lastRenderedRowId = incomingRowId;

    const emptyNotice = document.getElementById("empty-scan-notice");
    const liveContent = document.getElementById("live-content");
    const metaEl = document.getElementById("latest-scan-meta");

    state.latestScan = payload.scan || null;
    state.previousScan = payload.previous_scan || null;

    if (!state.latestScan) {
      emptyNotice.hidden = false;
      liveContent.hidden = true;
      metaEl.textContent = "Waiting for ESP32 scan telemetry...";
      document.getElementById("val-red").textContent = "—";
      document.getElementById("val-green").textContent = "—";
      document.getElementById("val-blue").textContent = "—";
      document.getElementById("latest-validation-badge").textContent = "NOT_LAB_VALIDATED";
      document.getElementById("prediction-text").textContent = "—";
      document.getElementById("ood-warning-box").hidden = true;
      document.getElementById("delta-sub").textContent = "Need at least 2 scans to compute deltas.";
      document.getElementById("delta-r").textContent = "—";
      document.getElementById("delta-g").textContent = "—";
      document.getElementById("delta-b").textContent = "—";
      renderNormalizedSwatch(null);
      updateCalibrationLiveBanner();
      return;
    }

    const s = state.latestScan;
    emptyNotice.hidden = true;
    liveContent.hidden = false;
    metaEl.textContent = `Scan ID: ${s.scan_id} | Device: ${s.device_id} | Received: ${formatTimestamp(s.received_at)}`;

    document.getElementById("val-red").textContent = formatChannelVal(s.red);
    document.getElementById("val-green").textContent = formatChannelVal(s.green);
    document.getElementById("val-blue").textContent = formatChannelVal(s.blue);

    document.getElementById("latest-validation-badge").textContent = s.validation_status || "NOT_LAB_VALIDATED";
    document.getElementById("prediction-text").textContent = s.prediction || "—";

    const distBadge = document.getElementById("dist-badge");
    const oodBox = document.getElementById("ood-warning-box");
    if (s.in_distribution) {
      distBadge.className = "badge badge-ok";
      distBadge.textContent = "IN TRAINING RANGE";
      oodBox.hidden = true;
    } else {
      distBadge.className = "badge badge-danger";
      distBadge.textContent = "OUT OF RANGE";
      oodBox.hidden = false;
    }

    document.getElementById("prediction-confidence").textContent =
      s.confidence !== null && s.confidence !== undefined
        ? `${(Number(s.confidence) * 100).toFixed(1)}%`
        : "N/A (Uncalibrated demo / OOD)";
    document.getElementById("prediction-distance").textContent =
      s.nearest_distance !== null && s.nearest_distance !== undefined ? String(s.nearest_distance) : "—";
    document.getElementById("prediction-zscore").textContent =
      s.max_abs_z !== null && s.max_abs_z !== undefined ? String(s.max_abs_z) : "—";
    document.getElementById("prediction-mqtt-status").textContent = s.mqtt_status || "—";

    renderNormalizedSwatch(s);

    const deltaSub = document.getElementById("delta-sub");
    if (state.previousScan) {
      const p = state.previousScan;
      const dr = Number(s.red) - Number(p.red);
      const dg = Number(s.green) - Number(p.green);
      const db = Number(s.blue) - Number(p.blue);
      const fmt = (n) => (n >= 0 ? `+${n.toFixed(0)}` : n.toFixed(0));
      deltaSub.textContent = `Current (${s.scan_id}) vs Previous (${p.scan_id})`;
      document.getElementById("delta-r").textContent = fmt(dr);
      document.getElementById("delta-g").textContent = fmt(dg);
      document.getElementById("delta-b").textContent = fmt(db);
    } else {
      deltaSub.textContent = "Need at least 2 scans to compute deltas.";
      document.getElementById("delta-r").textContent = "—";
      document.getElementById("delta-g").textContent = "—";
      document.getElementById("delta-b").textContent = "—";
    }

    updateCalibrationLiveBanner();
    handleAutoCaptureIfEnabled(s);
    handleAutoLogRecognitionIfEnabled(s);
  }

  function renderStatistics(stats) {
    state.stats = stats || null;
    if (!stats || !stats.total_scans) {
      document.getElementById("stats-breakdown-badge").textContent = "No scans yet";
      document.getElementById("stat-avg-rgb").textContent = "—";
      document.getElementById("stat-range-r").textContent = "—";
      document.getElementById("stat-range-g").textContent = "—";
      document.getElementById("stat-range-b").textContent = "—";
      document.getElementById("stat-range-split").textContent = "0 In / 0 Out";
      document.getElementById("stat-label-summary").textContent = "No classifications yet";
      return;
    }

    const avg = stats.averages || {};
    const rng = stats.ranges || {};
    const fmtRange = (pair) =>
      pair && pair[0] !== null && pair[1] !== null ? `${pair[0]} – ${pair[1]}` : "—";

    document.getElementById("stats-breakdown-badge").textContent = `${stats.total_scans} Total Scan(s)`;
    document.getElementById("stat-avg-rgb").textContent =
      `R:${avg.red ?? "—"} / G:${avg.green ?? "—"} / B:${avg.blue ?? "—"}`;
    document.getElementById("stat-range-r").textContent = fmtRange(rng.red);
    document.getElementById("stat-range-g").textContent = fmtRange(rng.green);
    document.getElementById("stat-range-b").textContent = fmtRange(rng.blue);
    document.getElementById("stat-range-split").textContent =
      `${stats.in_distribution_count ?? 0} In / ${stats.out_of_range_count ?? 0} Out`;

    const breakdown = stats.label_breakdown || {};
    const parts = Object.entries(breakdown).map(([k, v]) => `${k}: ${v}`);
    document.getElementById("stat-label-summary").textContent = parts.length ? parts.join(" | ") : "—";
  }

  function prepareCanvas(canvas, logicalHeight) {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const cssWidth = Math.max(320, Math.floor(canvas.parentElement ? canvas.parentElement.clientWidth - 20 : 560));
    canvas.width = Math.floor(cssWidth * dpr);
    canvas.height = Math.floor(logicalHeight * dpr);
    canvas.style.height = `${logicalHeight}px`;
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, cssWidth, logicalHeight);
    return { ctx, w: cssWidth, h: logicalHeight };
  }

  function formatCompactTick(num) {
    if (num >= 10000) return `${(num / 1000).toFixed(1)}k`;
    return String(Math.round(num));
  }

  function drawBarChart() {
    const canvas = document.getElementById("rgb-bar-chart");
    if (!canvas || document.getElementById("view-turmeric").hidden) return;
    const { ctx, w, h } = prepareCanvas(canvas, 240);

    const latest = state.latestScan;
    const refStats = (state.stats && state.stats.training_reference_stats) || {};
    const safeRef = refStats.Safe || null;
    const demoRef = refStats.Adulterated || null;

    if (!latest && !safeRef && !demoRef) {
      ctx.fillStyle = "#9aa7b8";
      ctx.font = "13px Segoe UI, sans-serif";
      ctx.textAlign = "left";
      ctx.fillText("Waiting for scan or training reference data.", 24, h / 2);
      return;
    }

    const pad = { top: 30, right: 16, bottom: 38, left: 60 };
    const plotW = w - pad.left - pad.right;
    const plotH = h - pad.top - pad.bottom;

    const channels = [
      { key: "R", scanKey: "red", color: "#ef4444" },
      { key: "G", scanKey: "green", color: "#22c55e" },
      { key: "B", scanKey: "blue", color: "#3b82f6" },
    ];

    const values = [];
    channels.forEach((c) => {
      if (latest) values.push(Number(latest[c.scanKey]));
      if (safeRef && safeRef[c.key]) values.push(Number(safeRef[c.key].mean));
      if (demoRef && demoRef[c.key]) values.push(Number(demoRef[c.key].mean));
    });
    const maxVal = Math.max(1200, ...(values.length ? values : [1200])) * 1.15;

    ctx.strokeStyle = "#243040";
    ctx.lineWidth = 1;
    ctx.fillStyle = "#9aa7b8";
    ctx.font = "11px Segoe UI, sans-serif";
    ctx.textAlign = "right";
    for (let i = 0; i <= 4; i++) {
      const y = pad.top + (plotH * i) / 4;
      const tickVal = Math.round(maxVal * (1 - i / 4));
      ctx.beginPath();
      ctx.moveTo(pad.left, y);
      ctx.lineTo(w - pad.right, y);
      ctx.stroke();
      ctx.fillText(String(tickVal), pad.left - 8, y + 4);
    }

    const groupW = plotW / channels.length;
    const barW = Math.max(16, Math.min(36, groupW / 4.2));
    const gap = Math.max(4, Math.min(10, barW * 0.25));

    channels.forEach((ch, idx) => {
      const cx = pad.left + groupW * idx + groupW / 2;
      const bars = [];
      if (latest) bars.push({ val: Number(latest[ch.scanKey]), color: ch.color });
      if (safeRef && safeRef[ch.key]) bars.push({ val: Number(safeRef[ch.key].mean), color: "#f59e0b" });
      if (demoRef && demoRef[ch.key]) bars.push({ val: Number(demoRef[ch.key].mean), color: "#64748b" });

      const totalGroupWidth = bars.length * barW + Math.max(0, bars.length - 1) * gap;
      const startX = cx - totalGroupWidth / 2;

      bars.forEach((b, bi) => {
        const bh = Math.max(2, (b.val / maxVal) * plotH);
        const bx = startX + bi * (barW + gap);
        const by = pad.top + plotH - bh;
        ctx.fillStyle = b.color;
        ctx.fillRect(bx, by, barW, bh);

        ctx.fillStyle = "#e2e8f0";
        ctx.font = "10px Segoe UI, sans-serif";
        ctx.textAlign = "center";
        ctx.fillText(formatCompactTick(b.val), bx + barW / 2, Math.max(pad.top + 8, by - 4));
      });

      ctx.fillStyle = "#cbd5e1";
      ctx.font = "12px Segoe UI, sans-serif";
      ctx.textAlign = "center";
      ctx.fillText(`${ch.key} Channel`, cx, h - 12);
    });

    ctx.textAlign = "left";
    ctx.font = "11px Segoe UI, sans-serif";
    ctx.fillStyle = "#e2e8f0";
    ctx.fillText("Current Scan (R/G/B) | Safe Mean (Amber) | Demo Mean (Slate)", pad.left, 15);
  }

  function drawTrendChart() {
    const canvas = document.getElementById("rgb-trend-chart");
    if (!canvas || document.getElementById("view-turmeric").hidden) return;
    const { ctx, w, h } = prepareCanvas(canvas, 315);

    const series = (state.stats && state.stats.recent_series) || [];
    if (!series.length) {
      ctx.fillStyle = "#9aa7b8";
      ctx.font = "13px Segoe UI, sans-serif";
      ctx.textAlign = "left";
      ctx.fillText("No scan history available yet for trend chart.", 24, h / 2);
      return;
    }

    const pad = { top: 30, right: 20, bottom: 38, left: 60 };
    const plotW = w - pad.left - pad.right;
    const plotH = h - pad.top - pad.bottom;

    let maxVal = 1200;
    series.forEach((pt) => {
      maxVal = Math.max(maxVal, Number(pt.red), Number(pt.green), Number(pt.blue));
    });
    maxVal *= 1.12;

    ctx.strokeStyle = "#243040";
    ctx.lineWidth = 1;
    ctx.fillStyle = "#9aa7b8";
    ctx.font = "11px Segoe UI, sans-serif";
    ctx.textAlign = "right";
    for (let i = 0; i <= 4; i++) {
      const y = pad.top + (plotH * i) / 4;
      const tick = Math.round(maxVal * (1 - i / 4));
      ctx.beginPath();
      ctx.moveTo(pad.left, y);
      ctx.lineTo(w - pad.right, y);
      ctx.stroke();
      ctx.fillText(String(tick), pad.left - 8, y + 4);
    }

    const channels = [
      { key: "red", label: "Red", color: "#ef4444" },
      { key: "green", label: "Green", color: "#22c55e" },
      { key: "blue", label: "Blue", color: "#3b82f6" },
    ];

    channels.forEach((ch) => {
      ctx.strokeStyle = ch.color;
      ctx.lineWidth = 2;
      ctx.beginPath();
      series.forEach((pt, idx) => {
        const x = series.length === 1 ? pad.left + plotW / 2 : pad.left + (plotW * idx) / (series.length - 1);
        const y = pad.top + plotH - (Number(pt[ch.key]) / maxVal) * plotH;
        if (idx === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.stroke();

      series.forEach((pt, idx) => {
        const x = series.length === 1 ? pad.left + plotW / 2 : pad.left + (plotW * idx) / (series.length - 1);
        const y = pad.top + plotH - (Number(pt[ch.key]) / maxVal) * plotH;
        ctx.fillStyle = ch.color;
        ctx.beginPath();
        ctx.arc(x, y, 3.2, 0, Math.PI * 2);
        ctx.fill();
      });
    });

    ctx.fillStyle = "#9aa7b8";
    ctx.font = "10px Segoe UI, sans-serif";
    ctx.textAlign = "center";
    const labelIndices = series.length === 1
      ? [0]
      : (series.length <= 5 ? series.map((_, i) => i) : [0, Math.floor((series.length - 1) / 2), series.length - 1]);

    labelIndices.forEach((idx) => {
      const x = series.length === 1 ? pad.left + plotW / 2 : pad.left + (plotW * idx) / (series.length - 1);
      const label = String(series[idx].scan_id || `#${idx + 1}`).slice(0, 14);
      ctx.fillText(label, x, h - 12);
    });

    let lx = pad.left;
    ctx.font = "11px Segoe UI, sans-serif";
    ctx.textAlign = "left";
    channels.forEach((ch) => {
      ctx.fillStyle = ch.color;
      ctx.fillRect(lx, 8, 10, 10);
      ctx.fillStyle = "#e2e8f0";
      ctx.fillText(ch.label, lx + 14, 17);
      lx += 62;
    });
    ctx.fillStyle = "#9aa7b8";
    ctx.fillText(`(${series.length} scan${series.length === 1 ? "" : "s"})`, lx + 4, 17);
  }

  function renderScansTable(scans, totalCount) {
    const tbody = document.getElementById("scans-tbody");
    const sub = document.getElementById("history-count-sub");
    if (sub) {
      sub.textContent = `Showing ${scans.length} of ${totalCount ?? scans.length} deduplicated scan(s) in SQLite`;
    }

    if (!scans || !scans.length) {
      tbody.innerHTML = '<tr><td colspan="9" class="table-empty">No matching scan records found.</td></tr>';
      return;
    }

    tbody.innerHTML = "";
    scans.forEach((s) => {
      const tr = document.createElement("tr");
      const cells = [
        s.scan_id,
        s.device_id,
        formatTimestamp(s.received_at),
        String(s.red),
        String(s.green),
        String(s.blue),
        s.prediction,
        s.validation_status,
        s.mqtt_status,
      ];
      cells.forEach((val, idx) => {
        const td = document.createElement("td");
        td.textContent = val;
        if (idx === 6 && !s.in_distribution) {
          td.style.color = "#fca5a5";
          td.style.fontWeight = "600";
        }
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
  }

  // =====================================================================
  // COLOUR CALIBRATION LOGIC
  // =====================================================================
  function setCalibrationFeedback(message, isError = false) {
    const box = document.getElementById("cal-feedback-box");
    if (!box) return;
    if (!message) {
      box.hidden = true;
      return;
    }
    box.textContent = message;
    box.classList.toggle("is-error", isError);
    box.hidden = false;
  }

  function updateCalibrationLiveBanner() {
    const el = document.getElementById("cal-live-scan-banner");
    if (!el) return;
    if (!state.latestScan) {
      el.textContent = "Latest live ESP32 scan: waiting...";
      return;
    }
    const s = state.latestScan;
    el.textContent = `Latest live ESP32 scan: ${s.scan_id} -> R:${s.red}, G:${s.green}, B:${s.blue}`;
  }

  function syncCalibrationTypeFields() {
    const typeSel = document.getElementById("cal-sample-type");
    if (!typeSel) return;
    const st = typeSel.value;
    const isSwatch = st === "swatch";
    const fam = document.getElementById("cal-colour-family");
    const shade = document.getElementById("cal-shade-name");
    const sid = document.getElementById("cal-sample-id");

    fam.disabled = !isSwatch;
    shade.disabled = !isSwatch;
    ["cal-ref-l", "cal-ref-a", "cal-ref-b"].forEach((id) => {
      const inp = document.getElementById(id);
      if (inp) inp.disabled = !isSwatch;
    });

    if (st === "dark_reference") {
      fam.value = "Dark";
      shade.value = "Dark Reference";
      if (!sid.value || sid.value.startsWith("WHITE_")) sid.value = "DARK_REF_01";
    } else if (st === "white_reference") {
      fam.value = "White";
      shade.value = "Matte White Reference";
      if (!sid.value || sid.value.startsWith("DARK_")) sid.value = "WHITE_REF_01";
    } else {
      if (fam.value === "Dark" || fam.value === "White") fam.value = "";
      if (shade.value === "Dark Reference" || shade.value === "Matte White Reference") shade.value = "";
      if (sid.value === "DARK_REF_01" || sid.value === "WHITE_REF_01") sid.value = "";
    }
  }

  function computeArrayMedian(values) {
    const sorted = [...values].sort((a, b) => a - b);
    const mid = Math.floor(sorted.length / 2);
    return sorted.length % 2 !== 0 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
  }

  function renderCalibrationBuffer() {
    const countEl = document.getElementById("cal-buf-count");
    const medEl = document.getElementById("cal-buf-median");
    const latestEl = document.getElementById("cal-buf-latest");
    const sumEl = document.getElementById("cal-buffer-summary");
    const tbody = document.getElementById("cal-buffer-tbody");

    const buf = state.calibrationBuffer;
    countEl.textContent = String(buf.length);
    sumEl.textContent = `${buf.length} reading(s) buffered — median R/G/B computed automatically`;

    if (!buf.length) {
      medEl.textContent = "—";
      latestEl.textContent = "—";
      tbody.innerHTML = '<tr><td colspan="5" class="table-empty">Press the ESP32 scan button and click "Add Latest Live Scan" (or enable Auto-Capture).</td></tr>';
      return;
    }

    const mr = computeArrayMedian(buf.map((x) => x.red));
    const mg = computeArrayMedian(buf.map((x) => x.green));
    const mb = computeArrayMedian(buf.map((x) => x.blue));
    const last = buf[buf.length - 1];
    medEl.textContent = `R:${mr.toFixed(1)} / G:${mg.toFixed(1)} / B:${mb.toFixed(1)}`;
    latestEl.textContent = `R:${last.red} / G:${last.green} / B:${last.blue}`;

    tbody.innerHTML = "";
    buf.forEach((item, idx) => {
      const tr = document.createElement("tr");
      [String(idx + 1), item.scan_id || "manual", String(item.red), String(item.green), String(item.blue)].forEach((val) => {
        const td = document.createElement("td");
        td.textContent = val;
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
  }

  function captureLatestLiveScanIntoBuffer(isAuto = false) {
    if (!state.latestScan) {
      if (!isAuto) setCalibrationFeedback("No live ESP32 scan available yet.", true);
      return;
    }
    const s = state.latestScan;
    if (state.calibrationBuffer.some((x) => x.scan_id === s.scan_id)) {
      if (!isAuto) {
        setCalibrationFeedback(
          `Scan '${s.scan_id}' is already buffered. Press the ESP32 button for a new repeated reading.`,
          true
        );
      }
      return;
    }
    state.calibrationBuffer.push({
      scan_id: s.scan_id,
      red: Number(s.red),
      green: Number(s.green),
      blue: Number(s.blue),
    });
    state.lastCapturedScanId = s.scan_id;
    setCalibrationFeedback(`Buffered ${s.scan_id} (R:${s.red}, G:${s.green}, B:${s.blue}).`, false);
    renderCalibrationBuffer();
  }

  function handleAutoCaptureIfEnabled(scan) {
    if (!state.autoCaptureEnabled || state.activeView !== "calibration" || !scan) return;
    if (scan.scan_id === state.lastCapturedScanId) return;
    captureLatestLiveScanIntoBuffer(true);
  }

  function renderSessionSelectors(sessions, activeSessionId) {
    const calSelect = document.getElementById("cal-session-select");
    const recSelect = document.getElementById("rec-session-select");
    const sidInput = document.getElementById("cal-session-input");
    const exportLink = document.getElementById("cal-export-link");

    if (!state.userPinnedSession && activeSessionId) {
      state.calibrationSessionId = activeSessionId;
    }

    const sessionIds = sessions.map((s) => s.session_id);
    if (state.calibrationSessionId && !sessionIds.includes(state.calibrationSessionId)) {
      sessionIds.unshift(state.calibrationSessionId);
    }

    const key = `${sessionIds.join("|")}::${state.calibrationSessionId}`;
    [calSelect, recSelect].forEach((sel) => {
      if (!sel || sel.dataset.renderKey === key) return;
      sel.dataset.renderKey = key;
      sel.innerHTML = "";
      sessionIds.forEach((sid) => {
        const opt = document.createElement("option");
        opt.value = sid;
        opt.textContent = sid;
        if (sid === state.calibrationSessionId) opt.selected = true;
        sel.appendChild(opt);
      });
    });

    if (sidInput && document.activeElement !== sidInput && !sidInput.value) {
      sidInput.value = state.calibrationSessionId;
    }
    if (exportLink) {
      exportLink.href = `/api/calibration/export?session_id=${encodeURIComponent(state.calibrationSessionId)}`;
    }
  }

  function renderCalibrationSummary(cal) {
    state.activeCalibration = cal || null;
    if (!cal) return;

    const dark = cal.dark_reference;
    const white = cal.white_reference;
    document.getElementById("cal-dark-status").textContent = dark ? "Captured" : "Missing";
    document.getElementById("cal-dark-median").textContent = dark
      ? `Median R:${dark.red.toFixed(1)} G:${dark.green.toFixed(1)} B:${dark.blue.toFixed(1)}`
      : "Capture covered/dark sensor scan";

    document.getElementById("cal-white-status").textContent = white ? "Captured" : "Missing";
    document.getElementById("cal-white-median").textContent = white
      ? `Median R:${white.red.toFixed(1)} G:${white.green.toFixed(1)} B:${white.blue.toFixed(1)}`
      : "Capture matte white card scan";

    document.getElementById("cal-swatch-count").textContent = `${cal.swatch_count ?? 0} Swatch(es)`;
    document.getElementById("cal-chart-count").textContent = `${cal.chart_reference_count ?? 0} / 4 with Chart CIE Lab`;
    document.getElementById("cal-ccm-status").textContent = cal.calibration_status || "UNVALIDATED";
    document.getElementById("cal-ccm-message").textContent = cal.calibration_message || "—";

    const fit = cal.fit_metrics;
    document.getElementById("cal-fit-residual").textContent = fit
      ? `Mean ${fit.mean_fit_delta_e_2000} / Max ${fit.max_fit_delta_e_2000}`
      : "—";
    document.getElementById("cal-fit-cond").textContent = fit
      ? `Condition # ${fit.condition_number} (${fit.chart_swatch_count} chart swatches)`
      : "No CIE matrix fitted yet";
  }

  function renderCalibrationSamplesTable(samples) {
    const tbody = document.getElementById("cal-samples-tbody");
    if (!samples || !samples.length) {
      tbody.innerHTML = '<tr><td colspan="11" class="table-empty">No calibration samples saved in this session yet.</td></tr>';
      return;
    }

    tbody.innerHTML = "";
    samples.forEach((s) => {
      const tr = document.createElement("tr");
      const labStr =
        s.ref_l !== null && s.ref_a !== null && s.ref_b !== null
          ? `${Number(s.ref_l).toFixed(1)}, ${Number(s.ref_a).toFixed(1)}, ${Number(s.ref_b).toFixed(1)}`
          : "—";
      const cells = [
        s.sample_id,
        s.calibration_session_id,
        s.sample_type,
        s.colour_family,
        s.shade_name,
        `${s.raw_red}, ${s.raw_green}, ${s.raw_blue}`,
        String(s.repeat_count),
        `${Number(s.median_red).toFixed(1)}, ${Number(s.median_green).toFixed(1)}, ${Number(s.median_blue).toFixed(1)}`,
        labStr,
        formatTimestamp(s.created_at),
      ];
      cells.forEach((val) => {
        const td = document.createElement("td");
        td.textContent = val;
        tr.appendChild(td);
      });

      const actionTd = document.createElement("td");
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn btn-danger-outline btn-small";
      delBtn.textContent = "Delete";
      delBtn.addEventListener("click", async () => {
        try {
          const res = await fetch(
            `/api/calibration/samples/${encodeURIComponent(s.calibration_session_id)}/${encodeURIComponent(s.sample_id)}`,
            { method: "DELETE" }
          );
          if (res.ok) {
            await refreshCalibrationView();
          }
        } catch (err) {
          setCalibrationFeedback(`Failed to delete sample: ${err.message}`, true);
        }
      });
      actionTd.appendChild(delBtn);
      tr.appendChild(actionTd);
      tbody.appendChild(tr);
    });
  }

  function renderBaselinePanel(baselineData) {
    if (!baselineData || !baselineData.baseline) return;
    const b = baselineData.baseline;
    const live = baselineData.live_evaluation;

    document.getElementById("base-val-r").textContent = formatChannelVal(b.red_baseline);
    document.getElementById("base-val-g").textContent = formatChannelVal(b.green_baseline);
    document.getElementById("base-val-b").textContent = formatChannelVal(b.blue_baseline);
    document.getElementById("base-active-triplet").textContent =
      `${formatChannelVal(b.red_baseline)} / ${formatChannelVal(b.green_baseline)} / ${formatChannelVal(b.blue_baseline)}`;
    document.getElementById("base-tol-label").textContent = `Tolerance: ±${b.tolerance_percent}%`;

    const badge = document.getElementById("base-cal-badge");
    const statusText = document.getElementById("base-cal-status-text");
    badge.textContent = b.status || "COMPLETE";
    badge.className = "badge badge-ok";
    statusText.textContent = b.is_default
      ? "COMPLETE (Default Sensor Baseline 1773 / 1419 / 1575 Active)"
      : "COMPLETE (Custom Sensor Baseline Active)";

    // Sync editable form fields only when user is not actively typing in them
    const rInp = document.getElementById("base-input-r");
    const gInp = document.getElementById("base-input-g");
    const bInp = document.getElementById("base-input-b");
    const tolInp = document.getElementById("base-input-tol");
    const rollInp = document.getElementById("base-input-rolling");
    const active = document.activeElement;
    if (![rInp, gInp, bInp, tolInp, rollInp].includes(active)) {
      rInp.value = String(b.red_baseline);
      gInp.value = String(b.green_baseline);
      bInp.value = String(b.blue_baseline);
      tolInp.value = String(b.tolerance_percent);
      rollInp.checked = Boolean(b.rolling_enabled);
    }

    if (!live) {
      document.getElementById("base-live-raw").textContent = "—";
      document.getElementById("base-live-scan-id").textContent = "Waiting for live scan...";
      document.getElementById("base-live-norm").textContent = "—";
      document.getElementById("base-live-median").textContent = "Median filter: —";
      document.getElementById("base-live-dev").textContent = "—";
      document.getElementById("base-stability-status").textContent = "WAITING_FOR_SCAN";
      document.getElementById("base-stability-detail").textContent = "Trigger ESP32 scan to evaluate stability.";
      return;
    }

    document.getElementById("base-live-raw").textContent =
      `R:${formatChannelVal(live.raw.red)} / G:${formatChannelVal(live.raw.green)} / B:${formatChannelVal(live.raw.blue)}`;
    document.getElementById("base-live-scan-id").textContent =
      `Scan ID: ${live.scan_id} (${formatTimestamp(live.received_at)})`;

    const n = live.normalized;
    document.getElementById("base-live-norm").textContent =
      `R:${n.red.toFixed(3)} / G:${n.green.toFixed(3)} / B:${n.blue.toFixed(3)}`;

    if (live.median_filtered_normalized) {
      const m = live.median_filtered_normalized;
      document.getElementById("base-live-median").textContent =
        `Median (${live.repeat_count} scans): R:${m.red.toFixed(3)} G:${m.green.toFixed(3)} B:${m.blue.toFixed(3)}`;
    } else {
      document.getElementById("base-live-median").textContent = "Median filter: single scan";
    }

    const d = live.deviation_percent;
    const fmtDev = (v) => `${v >= 0 ? "+" : ""}${Number(v).toFixed(2)}%`;
    document.getElementById("base-live-dev").textContent =
      `R:${fmtDev(d.red)} / G:${fmtDev(d.green)} / B:${fmtDev(d.blue)}`;

    document.getElementById("base-stability-status").textContent = live.stability_status;
    document.getElementById("base-stability-detail").textContent = live.stability_warning;
  }

  function setBaselineFeedback(message, isError = false) {
    const box = document.getElementById("base-feedback-box");
    if (!box) return;
    if (!message) {
      box.hidden = true;
      return;
    }
    box.textContent = message;
    box.classList.toggle("is-error", isError);
    box.hidden = false;
  }

  async function saveBaselineConfig(event) {
    event.preventDefault();
    const payload = {
      red_baseline: Number(document.getElementById("base-input-r").value),
      green_baseline: Number(document.getElementById("base-input-g").value),
      blue_baseline: Number(document.getElementById("base-input-b").value),
      tolerance_percent: Number(document.getElementById("base-input-tol").value),
      rolling_enabled: Boolean(document.getElementById("base-input-rolling").checked),
    };
    try {
      const res = await fetch("/api/calibration/baseline", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok) {
        setBaselineFeedback(data.error || `HTTP ${res.status}`, true);
        return;
      }
      setBaselineFeedback(
        `Saved baseline (R:${data.baseline.red_baseline}, G:${data.baseline.green_baseline}, B:${data.baseline.blue_baseline}, ±${data.baseline.tolerance_percent}%).`,
        false
      );
      await refreshCalibrationView();
    } catch (err) {
      setBaselineFeedback(`Failed to save baseline: ${err.message}`, true);
    }
  }

  async function resetBaselineConfig() {
    try {
      const res = await fetch("/api/calibration/baseline/reset", { method: "POST" });
      const data = await res.json();
      if (!res.ok) {
        setBaselineFeedback(data.error || `HTTP ${res.status}`, true);
        return;
      }
      setBaselineFeedback("Restored default sensor baseline (R:1773, G:1419, B:1575, ±5.0%).", false);
      await refreshCalibrationView();
    } catch (err) {
      setBaselineFeedback(`Failed to reset baseline: ${err.message}`, true);
    }
  }

  async function refreshCalibrationView(signal) {
    const sid = state.calibrationSessionId;
    const typeFilter = document.getElementById("cal-type-filter")?.value || "";
    const params = new URLSearchParams();
    if (sid) params.set("session_id", sid);
    if (typeFilter) params.set("sample_type", typeFilter);

    const [baseData, sessData, samplesData] = await Promise.all([
      fetchJsonNoStore("/api/calibration/baseline", signal),
      fetchJsonNoStore(`/api/calibration/sessions?session_id=${encodeURIComponent(sid)}`, signal),
      fetchJsonNoStore(`/api/calibration/samples?${params.toString()}`, signal),
    ]);

    renderBaselinePanel(baseData);
    state.calibrationSessions = sessData.sessions || [];
    renderSessionSelectors(state.calibrationSessions, sessData.active_session_id);
    renderCalibrationSummary(samplesData.calibration || sessData.calibration);
    renderCalibrationSamplesTable(samplesData.samples || []);
  }

  async function saveCalibrationSample(event) {
    event.preventDefault();
    const sidInput = document.getElementById("cal-session-input").value.trim() || state.calibrationSessionId;
    state.calibrationSessionId = sidInput;

    const sampleType = document.getElementById("cal-sample-type").value;
    const sampleId = document.getElementById("cal-sample-id").value.trim();
    const colourFamily = document.getElementById("cal-colour-family").value.trim();
    const shadeName = document.getElementById("cal-shade-name").value.trim();
    const refL = document.getElementById("cal-ref-l").value.trim();
    const refA = document.getElementById("cal-ref-a").value.trim();
    const refB = document.getElementById("cal-ref-b").value.trim();

    if (!state.calibrationBuffer.length) {
      setCalibrationFeedback("Buffer at least 1 live reading before saving.", true);
      return;
    }

    const payload = {
      calibration_session_id: sidInput,
      sample_id: sampleId,
      sample_type: sampleType,
      colour_family: colourFamily,
      shade_name: shadeName,
      readings: state.calibrationBuffer.map((x) => [x.red, x.green, x.blue]),
      source_scan_ids: state.calibrationBuffer.map((x) => x.scan_id).filter(Boolean),
    };
    if (refL !== "" || refA !== "" || refB !== "") {
      payload.ref_l = refL;
      payload.ref_a = refA;
      payload.ref_b = refB;
    }

    try {
      const res = await fetch("/api/calibration/samples", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok) {
        setCalibrationFeedback(data.error || `HTTP ${res.status}`, true);
        return;
      }
      state.calibrationBuffer = [];
      renderCalibrationBuffer();
      setCalibrationFeedback(`Saved '${sampleId}' (${data.sample.repeat_count} repeat(s)) to '${sidInput}'.`, false);
      await refreshCalibrationView();
    } catch (err) {
      setCalibrationFeedback(`Save failed: ${err.message}`, true);
    }
  }

  // =====================================================================
  // COLOUR RECOGNITION LOGIC
  // =====================================================================
  function renderRecognitionPayload(data) {
    const rec = data.recognition;
    const notice = document.getElementById("rec-status-notice");
    const titleEl = document.getElementById("rec-status-title");
    const detailEl = document.getElementById("rec-status-detail");
    const metaEl = document.getElementById("rec-scan-meta");

    if (!data.has_scan || !rec) {
      metaEl.textContent = "Waiting for live ESP32 scan telemetry...";
      notice.hidden = false;
      titleEl.textContent = data.calibration_status || "NO SCAN DATA";
      detailEl.textContent = data.calibration_message || "Trigger an ESP32 scan first.";
      document.getElementById("rec-raw-rgb").textContent = "—";
      document.getElementById("rec-norm-rgb").textContent = "—";
      document.getElementById("rec-preview-swatch").style.background = "#111827";
      document.getElementById("rec-preview-hex").textContent = "Uncalibrated";
      document.getElementById("rec-comparisons-tbody").innerHTML =
        '<tr><td colspan="6" class="table-empty">No live reading available yet.</td></tr>';
      return;
    }

    metaEl.textContent = `Scan ID: ${rec.scan_id} | Received: ${formatTimestamp(data.received_at)} | Session: ${data.active_session_id || "None"}`;
    document.getElementById("rec-raw-rgb").textContent =
      `R:${rec.raw_rgb.red} / G:${rec.raw_rgb.green} / B:${rec.raw_rgb.blue}`;
    document.getElementById("rec-raw-scan-id").textContent = `Scan ID: ${rec.scan_id}`;

    if (rec.normalized_rgb) {
      const n = rec.normalized_rgb;
      document.getElementById("rec-norm-rgb").textContent =
        `R:${n.red.toFixed(3)} / G:${n.green.toFixed(3)} / B:${n.blue.toFixed(3)}`;
      document.getElementById("rec-norm-status").textContent = `${rec.stability_status || rec.normalization_status}: ${rec.stability_warning || rec.normalization_message}`;
    } else {
      document.getElementById("rec-norm-rgb").textContent = "Unavailable";
      document.getElementById("rec-norm-status").textContent = `${rec.normalization_status}: ${rec.normalization_message}`;
    }

    const ratios = rec.relative_ratios;
    const devs = rec.deviation_percent;
    document.getElementById("rec-rel-ratios").textContent = ratios
      ? `R:${ratios.red.toFixed(3)} | G:${ratios.green.toFixed(3)} | B:${ratios.blue.toFixed(3)}`
      : "—";
    if (devs) {
      const fmtD = (v) => `${v >= 0 ? "+" : ""}${Number(v).toFixed(2)}%`;
      document.getElementById("rec-dev-summary").textContent =
        `Deviation vs baseline: R ${fmtD(devs.red)}, G ${fmtD(devs.green)}, B ${fmtD(devs.blue)}`;
    } else {
      document.getElementById("rec-dev-summary").textContent = "—";
    }

    const swatch = document.getElementById("rec-preview-swatch");
    const hexEl = document.getElementById("rec-preview-hex");
    if (rec.approx_preview_hex) {
      swatch.style.background = rec.approx_preview_hex;
      hexEl.textContent = rec.cie_calibrated
        ? `${rec.approx_preview_hex} (Calibrated XYZ -> approx sRGB)`
        : `${rec.approx_preview_hex} (Relative normalized preview — not sRGB)`;
    } else {
      swatch.style.background = "#111827";
      hexEl.textContent = "Unavailable";
    }

    const calBadge = document.getElementById("rec-cal-badge");
    const isCalibratedCie = rec.cie_calibrated === true;
    const isBaselineActive = rec.calibration_status && rec.calibration_status.startsWith("SENSOR_BASELINE");
    calBadge.className = isCalibratedCie || isBaselineActive ? "badge badge-ok" : "badge badge-warn";
    calBadge.textContent = rec.calibration_status || "SENSOR_BASELINE_COMPLETE";

    document.getElementById("rec-family-shade").textContent = `${rec.colour_family} — ${rec.closest_shade}`;
    document.getElementById("rec-colour-family").textContent = rec.colour_family;
    document.getElementById("rec-closest-shade").textContent = rec.closest_shade;
    document.getElementById("rec-approx-lab").textContent = rec.approx_lab
      ? `L*:${rec.approx_lab.L}  a*:${rec.approx_lab.a}  b*:${rec.approx_lab.b}`
      : "Uncalibrated (Relative Mode)";

    if (rec.delta_e_2000 !== null && rec.delta_e_2000 !== undefined) {
      document.getElementById("rec-delta-e").textContent = `ΔE2000: ${rec.delta_e_2000}`;
    } else if (rec.relative_palette_distance !== null && rec.relative_palette_distance !== undefined) {
      document.getElementById("rec-delta-e").textContent = `Palette dist: ${rec.relative_palette_distance}`;
    } else {
      document.getElementById("rec-delta-e").textContent = "— (No CIE chart)";
    }

    document.getElementById("rec-reliability").textContent = rec.reliability;
    document.getElementById("rec-cal-status").textContent = rec.calibration_status;

    if (rec.stability_status === "SATURATED" || rec.stability_status === "OUTSIDE_BASELINE_TOLERANCE" || rec.stability_status === "NOISY_READINGS") {
      notice.hidden = false;
      titleEl.textContent = `${rec.stability_status}`;
      detailEl.textContent = rec.stability_warning || rec.calibration_message;
    } else {
      notice.hidden = true;
    }

    const compTbody = document.getElementById("rec-comparisons-tbody");
    const refs = rec.references || [];
    if (!refs.length) {
      compTbody.innerHTML = '<tr><td colspan="6" class="table-empty">No optional swatch palette recorded — using automatic baseline relative analysis.</td></tr>';
    } else {
      compTbody.innerHTML = "";
      refs.forEach((item) => {
        const tr = document.createElement("tr");
        const refValStr = item.lab
          ? `Lab(${item.lab.L}, ${item.lab.a}, ${item.lab.b})`
          : (item.norm_rgb ? `Norm(${item.norm_rgb.red}, ${item.norm_rgb.green}, ${item.norm_rgb.blue})` : "—");
        const distStr = item.delta_e_2000 !== null && item.delta_e_2000 !== undefined
          ? `ΔE ${item.delta_e_2000}`
          : String(item.relative_distance ?? "—");
        [
          item.sample_id,
          item.colour_family,
          item.shade_name,
          refValStr,
          item.lab_source,
          distStr,
        ].forEach((val) => {
          const td = document.createElement("td");
          td.textContent = val;
          tr.appendChild(td);
        });
        compTbody.appendChild(tr);
      });
    }
  }

  function renderRecognitionHistory(history) {
    const tbody = document.getElementById("rec-history-tbody");
    if (!history || !history.length) {
      tbody.innerHTML = '<tr><td colspan="11" class="table-empty">No colour recognition measurements recorded yet.</td></tr>';
      return;
    }
    tbody.innerHTML = "";
    history.forEach((row) => {
      const tr = document.createElement("tr");
      const normStr =
        row.norm_red !== null ? `${Number(row.norm_red).toFixed(3)}, ${Number(row.norm_green).toFixed(3)}, ${Number(row.norm_blue).toFixed(3)}` : "—";
      const labStr =
        row.approx_l !== null ? `${Number(row.approx_l).toFixed(1)}, ${Number(row.approx_a).toFixed(1)}, ${Number(row.approx_b).toFixed(1)}` : "—";
      [
        formatTimestamp(row.created_at),
        row.scan_id || "manual",
        row.calibration_session_id,
        `${row.raw_red}, ${row.raw_green}, ${row.raw_blue}`,
        normStr,
        labStr,
        row.colour_family,
        row.closest_shade,
        row.delta_e_2000 !== null ? String(row.delta_e_2000) : "—",
        row.reliability,
        row.calibration_status,
      ].forEach((val) => {
        const td = document.createElement("td");
        td.textContent = val;
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
  }

  async function refreshRecognitionView(signal) {
    const sid = state.calibrationSessionId;
    const useMedian = Boolean(document.getElementById("rec-use-median")?.checked);
    const [sessData, recData, histData] = await Promise.all([
      fetchJsonNoStore(`/api/calibration/sessions?session_id=${encodeURIComponent(sid)}`, signal),
      fetchJsonNoStore(`/api/colour/recognize-latest?session_id=${encodeURIComponent(sid)}&use_median=${useMedian}`, signal),
      fetchJsonNoStore(`/api/colour/history?limit=50`, signal),
    ]);
    state.calibrationSessions = sessData.sessions || [];
    renderSessionSelectors(state.calibrationSessions, sessData.active_session_id);
    renderRecognitionPayload(recData);
    renderRecognitionHistory(histData.history || []);
  }

  async function recordCurrentRecognitionMeasurement() {
    const useMedian = Boolean(document.getElementById("rec-use-median")?.checked);
    try {
      const res = await fetch("/api/colour/recognize", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          calibration_session_id: state.calibrationSessionId,
          use_median: useMedian,
          save_history: true,
        }),
      });
      if (res.ok) {
        await refreshRecognitionView();
      }
    } catch (err) {
      console.error("Failed to record colour recognition:", err);
    }
  }

  function handleAutoLogRecognitionIfEnabled(scan) {
    if (!state.autoLogRecognition || state.activeView !== "recognition" || !scan) return;
    if (scan.scan_id === state.lastAutoLoggedScanId) return;
    state.lastAutoLoggedScanId = scan.scan_id;
    recordCurrentRecognitionMeasurement();
  }

  // =====================================================================
  // POLLING & REFRESH LIFECYCLE
  // =====================================================================
  function scheduleNextPoll() {
    if (state.pollTimerId) {
      clearTimeout(state.pollTimerId);
      state.pollTimerId = null;
    }
    if (!state.autoPollEnabled) return;
    state.pollTimerId = setTimeout(() => {
      refreshAll({ trigger: "poll" });
    }, POLL_INTERVAL_MS);
  }

  async function fetchJsonNoStore(url, signal) {
    const res = await fetch(url, {
      method: "GET",
      cache: "no-store",
      headers: { "Accept": "application/json" },
      signal,
    });
    if (!res.ok) {
      throw new Error(`HTTP ${res.status} from ${url}`);
    }
    return res.json();
  }

  async function refreshAll(options = {}) {
    const trigger = options.trigger || "manual";

    if (state.activeController) {
      if (trigger === "poll") {
        return;
      }
      state.activeController.abort();
      state.activeController = null;
    }

    if (state.pollTimerId) {
      clearTimeout(state.pollTimerId);
      state.pollTimerId = null;
    }

    const controller = new AbortController();
    state.activeController = controller;
    state.activeTrigger = trigger;
    const seq = ++state.requestSeq;
    const timeoutId = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);

    setLoadingState(true);

    const search = document.getElementById("search-input").value.trim();
    const distFilter = document.getElementById("dist-filter").value;
    const scansParams = new URLSearchParams({ limit: "50" });
    if (search) scansParams.set("search", search);
    if (distFilter) scansParams.set("in_distribution", distFilter);

    try {
      const [statusData, latestData, statsData, scansData] = await Promise.all([
        fetchJsonNoStore("/api/status", controller.signal),
        fetchJsonNoStore("/api/latest-scan", controller.signal),
        fetchJsonNoStore("/api/statistics", controller.signal),
        fetchJsonNoStore(`/api/scans?${scansParams.toString()}`, controller.signal),
      ]);

      if (seq !== state.requestSeq || seq < state.lastAppliedSeq) return;
      state.lastAppliedSeq = seq;

      hideErrorBanner();
      renderStatus(statusData);
      renderLatestScan(latestData);
      renderStatistics(statsData);
      renderScansTable(scansData.scans || [], scansData.total);

      drawBarChart();
      drawTrendChart();

      if (state.activeView === "calibration") {
        await refreshCalibrationView(controller.signal);
      } else if (state.activeView === "recognition") {
        await refreshRecognitionView(controller.signal);
      }

      state.lastRefreshedAt = new Date();
      document.getElementById("last-refreshed-time").textContent =
        state.lastRefreshedAt.toLocaleTimeString();
    } catch (err) {
      if (err && err.name === "AbortError" && seq !== state.requestSeq) {
        return;
      }
      if (seq !== state.requestSeq) return;
      const reason = err && err.name === "AbortError"
        ? "Request timed out waiting for Flask API"
        : (err && err.message ? err.message : "Failed to connect to Flask API");
      showErrorBanner(`${reason} — Live status cannot be verified.`);
      markBackendUnavailable(reason);
      console.error("SpectraSafe refresh failed:", err);
    } finally {
      clearTimeout(timeoutId);
      if (state.activeController === controller) {
        state.activeController = null;
        state.activeTrigger = null;
        setLoadingState(false);
        scheduleNextPoll();
      }
    }
  }

  function toggleAutoPolling() {
    state.autoPollEnabled = !state.autoPollEnabled;
    const btn = document.getElementById("auto-poll-btn");
    btn.textContent = state.autoPollEnabled ? "Auto: 1s ON" : "Auto: PAUSED";
    btn.setAttribute("aria-pressed", state.autoPollEnabled ? "true" : "false");
    btn.classList.toggle("is-paused", !state.autoPollEnabled);
    if (state.autoPollEnabled) {
      refreshAll({ trigger: "manual" });
    } else if (state.pollTimerId) {
      clearTimeout(state.pollTimerId);
      state.pollTimerId = null;
    }
  }

  function clearFilters() {
    document.getElementById("search-input").value = "";
    document.getElementById("dist-filter").value = "";
    refreshAll({ trigger: "filter" });
  }

  // Wire listeners
  document.getElementById("refresh-btn").addEventListener("click", () => refreshAll({ trigger: "manual" }));
  document.getElementById("error-retry-btn").addEventListener("click", () => refreshAll({ trigger: "manual" }));
  document.getElementById("auto-poll-btn").addEventListener("click", toggleAutoPolling);
  document.getElementById("clear-filters-btn").addEventListener("click", clearFilters);
  document.getElementById("dist-filter").addEventListener("change", () => refreshAll({ trigger: "filter" }));
  document.getElementById("search-input").addEventListener("input", () => {
    if (state.searchTimerId) clearTimeout(state.searchTimerId);
    state.searchTimerId = setTimeout(() => refreshAll({ trigger: "filter" }), SEARCH_DEBOUNCE_MS);
  });

  // View tab listeners
  ["turmeric", "calibration", "recognition"].forEach((view) => {
    const btn = document.getElementById(`tab-${view}`);
    if (btn) btn.addEventListener("click", () => switchView(view));
  });

  // Baseline Calibration UI listeners
  document.getElementById("base-config-form")?.addEventListener("submit", saveBaselineConfig);
  document.getElementById("base-reset-btn")?.addEventListener("click", resetBaselineConfig);
  document.getElementById("rec-use-median")?.addEventListener("change", () => refreshRecognitionView());

  // Calibration UI listeners
  document.getElementById("cal-sample-type")?.addEventListener("change", syncCalibrationTypeFields);
  document.getElementById("cal-capture-btn")?.addEventListener("click", () => captureLatestLiveScanIntoBuffer(false));
  document.getElementById("cal-autocapture-btn")?.addEventListener("click", () => {
    state.autoCaptureEnabled = !state.autoCaptureEnabled;
    const btn = document.getElementById("cal-autocapture-btn");
    btn.textContent = state.autoCaptureEnabled ? "Auto-Capture Live: ON" : "Auto-Capture Live: OFF";
    btn.setAttribute("aria-pressed", state.autoCaptureEnabled ? "true" : "false");
    btn.classList.toggle("btn-primary", state.autoCaptureEnabled);
  });
  document.getElementById("cal-clear-buffer-btn")?.addEventListener("click", () => {
    state.calibrationBuffer = [];
    renderCalibrationBuffer();
    setCalibrationFeedback("");
  });
  document.getElementById("cal-sample-form")?.addEventListener("submit", saveCalibrationSample);
  document.getElementById("cal-session-select")?.addEventListener("change", (e) => {
    state.userPinnedSession = true;
    state.calibrationSessionId = e.target.value;
    document.getElementById("cal-session-input").value = e.target.value;
    refreshCalibrationView();
  });
  document.getElementById("cal-new-session-btn")?.addEventListener("click", () => {
    const newId = `cal_${new Date().toISOString().replace(/[-:T]/g, "").slice(0, 14)}`;
    state.userPinnedSession = true;
    state.calibrationSessionId = newId;
    document.getElementById("cal-session-input").value = newId;
    state.calibrationBuffer = [];
    renderCalibrationBuffer();
    setCalibrationFeedback(`Prepared new session '${newId}'. Capture Dark, White, and Swatch samples to populate it.`);
    refreshCalibrationView();
  });
  document.getElementById("cal-type-filter")?.addEventListener("change", () => refreshCalibrationView());

  // Colour Recognition UI listeners
  document.getElementById("rec-session-select")?.addEventListener("change", (e) => {
    state.userPinnedSession = true;
    state.calibrationSessionId = e.target.value;
    refreshRecognitionView();
  });
  document.getElementById("rec-save-history-btn")?.addEventListener("click", recordCurrentRecognitionMeasurement);
  document.getElementById("rec-autolog-btn")?.addEventListener("click", () => {
    state.autoLogRecognition = !state.autoLogRecognition;
    const btn = document.getElementById("rec-autolog-btn");
    btn.textContent = state.autoLogRecognition ? "Auto-Log Scans: ON" : "Auto-Log Scans: OFF";
    btn.setAttribute("aria-pressed", state.autoLogRecognition ? "true" : "false");
    btn.classList.toggle("btn-primary", state.autoLogRecognition);
  });

  window.addEventListener("resize", () => {
    drawBarChart();
    drawTrendChart();
  });

  window.__spectrasafeDashboard = {
    refresh: () => refreshAll({ trigger: "manual" }),
    switchView,
    getState: () => ({
      activeView: state.activeView,
      lastRenderedRowId: state.lastRenderedRowId,
      requestSeq: state.requestSeq,
      isRefreshing: state.isRefreshing,
      autoPollEnabled: state.autoPollEnabled,
      hasLatestScan: Boolean(state.latestScan),
      calibrationSessionId: state.calibrationSessionId,
    }),
  };

  // Detect URL path /calibration or /colour-recognition
  const path = window.location.pathname.toLowerCase();
  if (path.includes("calibration")) state.activeView = "calibration";
  else if (path.includes("colour") || path.includes("recognition")) state.activeView = "recognition";

  const initialAutoBtn = document.getElementById("auto-poll-btn");
  if (initialAutoBtn) {
    initialAutoBtn.textContent = state.autoPollEnabled ? "Auto: 1s ON" : "Auto: PAUSED";
  }

  syncCalibrationTypeFields();
  switchView(state.activeView);
  refreshAll({ trigger: "init" });
})();
