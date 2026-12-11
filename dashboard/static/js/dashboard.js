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
    lastBarChartKey: "",
    lastTrendChartKey: "",

    // Calibration state
    calibrationSessionId: "cal_session_01",
    userPinnedSession: false,
    calibrationSessions: [],
    activeCalibration: null,

    // India Spice Intelligence state
    indiaOptionsLoaded: false,
    indiaLastEvaluatedRowId: null,
    indiaCatalog: null,
    indiaLastScanResult: null,
    indiaCatalogSeq: 0,
    indiaCatalogController: null,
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

  function formatDateOnly(isoStr) {
    if (!isoStr) return "—";
    const parsed = new Date(isoStr);
    if (Number.isNaN(parsed.getTime())) return isoStr;
    return parsed.toLocaleDateString();
  }

  function setTextIfChanged(el, text) {
    if (el && el.textContent !== text) {
      el.textContent = text;
    }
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
    const nextClass = pillClassForStatus(statusValue);
    if (!pill.classList.contains(nextClass)) {
      pill.classList.remove("ok", "warn", "err");
      pill.classList.add(nextClass);
    }
    setTextIfChanged(label, statusValue || "UNKNOWN");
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

  function markBackendUnavailable(_reasonText) {
    updatePill("pill-esp32", "status-esp32", "UNKNOWN");
    updatePill("pill-mqtt", "status-mqtt", "UNKNOWN");
    updatePill("pill-receiver", "status-receiver", "UNKNOWN");
  }

  function switchView(viewName) {
    const valid = ["turmeric", "calibration", "india"];
    const target = valid.includes(viewName) ? viewName : "turmeric";
    state.activeView = target;

    valid.forEach((v) => {
      const section = document.getElementById(`view-${v}`);
      const tab = document.getElementById(`tab-${v}`);
      if (section) section.hidden = v !== target;
      if (tab) {
        tab.classList.toggle("is-active", v === target);
        tab.setAttribute("aria-selected", v === target ? "true" : "false");
      }
    });

    if (target === "turmeric") {
      drawBarChart(true);
      drawTrendChart(true);
    } else if (target === "calibration") {
      refreshCalibrationView();
    } else if (target === "india") {
      refreshIndiaView();
    }
  }

  function renderStatus(data) {
    setTextIfChanged(document.getElementById("overview-total-scans"), String(data.total_scans ?? 0));

    const c = data.components || {};
    const esp32 = c.esp32 || {};
    const mqtt = c.mqtt_broker || {};
    const rx = c.python_receiver || {};

    updatePill("pill-esp32", "status-esp32", esp32.status);
    updatePill("pill-mqtt", "status-mqtt", mqtt.status);
    updatePill("pill-receiver", "status-receiver", rx.status);
  }

  function renderNormalizedSwatch(scan) {
    const swatch = document.getElementById("color-swatch");
    const hexLabel = document.getElementById("swatch-hex");
    if (!scan) {
      swatch.style.background = "#18181B";
      hexLabel.textContent = "#A1A1AA";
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
  }

  function renderStatistics(stats) {
    state.stats = stats || null;
  }

  function prepareCanvas(canvas, logicalHeight) {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const cssWidth = Math.max(320, Math.floor(canvas.parentElement ? canvas.parentElement.clientWidth - 20 : 560));
    const targetW = Math.floor(cssWidth * dpr);
    const targetH = Math.floor(logicalHeight * dpr);
    if (canvas.width !== targetW || canvas.height !== targetH) {
      canvas.width = targetW;
      canvas.height = targetH;
      canvas.style.height = `${logicalHeight}px`;
    }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, cssWidth, logicalHeight);
    return { ctx, w: cssWidth, h: logicalHeight };
  }

  function formatCompactTick(num) {
    if (num >= 10000) return `${(num / 1000).toFixed(1)}k`;
    return String(Math.round(num));
  }

  function drawBarChart(force = false) {
    const canvas = document.getElementById("rgb-bar-chart");
    if (!canvas || document.getElementById("view-turmeric").hidden) return;
    const cssWidth = Math.max(320, Math.floor(canvas.parentElement ? canvas.parentElement.clientWidth - 20 : 560));

    const latest = state.latestScan;
    const refStats = (state.stats && state.stats.training_reference_stats) || {};
    const safeRef = refStats.Safe || null;
    const demoRef = refStats.Adulterated || null;

    const chartKey = `${cssWidth}|${latest ? `${latest.id}:${latest.red}:${latest.green}:${latest.blue}` : "none"}|${Boolean(safeRef)}|${Boolean(demoRef)}`;
    if (!force && state.lastBarChartKey === chartKey) return;
    state.lastBarChartKey = chartKey;

    const { ctx, w, h } = prepareCanvas(canvas, 240);

    if (!latest && !safeRef && !demoRef) {
      ctx.fillStyle = "#A1A1AA";
      ctx.font = "13px Inter, system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif";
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

    ctx.strokeStyle = "#27272A";
    ctx.lineWidth = 1;
    ctx.fillStyle = "#A1A1AA";
    ctx.font = "11px Inter, system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif";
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

        ctx.fillStyle = "#FAFAFA";
        ctx.font = "10px Inter, system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif";
        ctx.textAlign = "center";
        ctx.fillText(formatCompactTick(b.val), bx + barW / 2, Math.max(pad.top + 8, by - 4));
      });

      ctx.fillStyle = "#A1A1AA";
      ctx.font = "12px Inter, system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif";
      ctx.textAlign = "center";
      ctx.fillText(`${ch.key} Channel`, cx, h - 12);
    });

    ctx.textAlign = "left";
    ctx.font = "11px Inter, system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif";
    ctx.fillStyle = "#FAFAFA";
    ctx.fillText("Current Scan (R/G/B) | Safe Mean (Amber) | Demo Mean (Slate)", pad.left, 15);
  }

  function drawTrendChart(force = false) {
    const canvas = document.getElementById("rgb-trend-chart");
    if (!canvas || document.getElementById("view-turmeric").hidden) return;
    const cssWidth = Math.max(320, Math.floor(canvas.parentElement ? canvas.parentElement.clientWidth - 20 : 560));
    const series = (state.stats && state.stats.recent_series) || [];
    const lastPt = series.length ? series[series.length - 1] : null;
    const chartKey = `${cssWidth}|${series.length}|${series[0]?.scan_id ?? ""}|${lastPt ? `${lastPt.scan_id}:${lastPt.red}:${lastPt.green}:${lastPt.blue}` : "none"}`;
    if (!force && state.lastTrendChartKey === chartKey) return;
    state.lastTrendChartKey = chartKey;

    const { ctx, w, h } = prepareCanvas(canvas, 315);
    if (!series.length) {
      ctx.fillStyle = "#A1A1AA";
      ctx.font = "13px Inter, system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif";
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

    ctx.strokeStyle = "#27272A";
    ctx.lineWidth = 1;
    ctx.fillStyle = "#A1A1AA";
    ctx.font = "11px Inter, system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif";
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

    ctx.fillStyle = "#A1A1AA";
    ctx.font = "10px Inter, system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif";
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
    ctx.font = "11px Inter, system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif";
    ctx.textAlign = "left";
    channels.forEach((ch) => {
      ctx.fillStyle = ch.color;
      ctx.fillRect(lx, 8, 10, 10);
      ctx.fillStyle = "#FAFAFA";
      ctx.fillText(ch.label, lx + 14, 17);
      lx += 62;
    });
    ctx.fillStyle = "#A1A1AA";
    ctx.fillText(`(${series.length} scan${series.length === 1 ? "" : "s"})`, lx + 4, 17);
  }

  function renderScansTable(scans, totalCount) {
    const tbody = document.getElementById("scans-tbody");
    const sub = document.getElementById("history-count-sub");
    if (sub) {
      setTextIfChanged(sub, `Showing ${scans.length} of ${totalCount ?? scans.length} deduplicated scan(s) in SQLite`);
    }

    const renderKey = !scans || !scans.length
      ? "empty"
      : `${totalCount ?? scans.length}|${scans.map((s) => `${s.id}:${s.mqtt_status}`).join(",")}`;
    if (tbody.dataset.renderKey === renderKey) return;
    tbody.dataset.renderKey = renderKey;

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
          td.style.color = "#F87171";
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
  function renderSessionSelectors(sessions, activeSessionId) {
    const calSelect = document.getElementById("cal-session-select");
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
    [calSelect].forEach((sel) => {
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
    const renderKey = !samples || !samples.length
      ? "empty"
      : samples.map((s) => `${s.calibration_session_id}:${s.sample_id}:${s.repeat_count}:${s.created_at}`).join("|");
    if (tbody.dataset.renderKey === renderKey) return;
    tbody.dataset.renderKey = renderKey;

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
          console.error(`Failed to delete sample: ${err.message}`);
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
      ? `COMPLETE (Default Sensor Baseline ${formatChannelVal(b.red_baseline)} / ${formatChannelVal(b.green_baseline)} / ${formatChannelVal(b.blue_baseline)} Active)`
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
      setBaselineFeedback(
        `Restored default sensor baseline (R:${data.baseline.red_baseline}, G:${data.baseline.green_baseline}, B:${data.baseline.blue_baseline}, ±${data.baseline.tolerance_percent}%).`,
        false
      );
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

  // =====================================================================
  // INDIA SPICE INTELLIGENCE (STATE -> SPICE -> SCAN -> COMPARE -> RESULT)
  // =====================================================================
  function setWorkflowStep(activeId) {
    const order = ["wf-step-state", "wf-step-spice", "wf-step-scan", "wf-step-compare", "wf-step-result"];
    const activeIdx = order.indexOf(activeId);
    order.forEach((id, idx) => {
      const el = document.getElementById(id);
      if (el) el.classList.toggle("is-active", idx <= activeIdx);
    });
  }

  function updateIndiaReadyHint() {
    const hintEl = document.getElementById("india-live-ready-hint");
    if (!hintEl) return;
    const scan = state.latestScan;
    if (!scan) {
      setTextIfChanged(hintEl, "No ESP32 reading yet — press ESP32 push button (GPIO 32), then click SCAN SAMPLE.");
      return;
    }
    if (state.indiaLastEvaluatedRowId !== null && Number(scan.id) <= Number(state.indiaLastEvaluatedRowId)) {
      setTextIfChanged(hintEl, `Scan ${scan.scan_id} already evaluated — press ESP32 GPIO 32 for a fresh sample.`);
      return;
    }
    const parsed = scan.received_at ? new Date(scan.received_at) : null;
    const ageSec = parsed && !Number.isNaN(parsed.getTime())
      ? Math.max(0, Math.round((Date.now() - parsed.getTime()) / 1000))
      : null;
    if (ageSec !== null && ageSec > 45) {
      setTextIfChanged(hintEl, `Latest scan (${scan.scan_id}) is ${ageSec}s old (stale) — press ESP32 GPIO 32 for a fresh scan.`);
    } else {
      setTextIfChanged(hintEl, `Fresh ESP32 scan ready (${scan.scan_id}) — click SCAN SAMPLE.`);
    }
  }

  function formatDatasetSummary(summary) {
    if (!summary) return "Dataset unavailable";
    return (
      `${summary.total_records} records · ${summary.state_ut_count} States/UTs · ` +
      `${summary.spice_count} spices · ${summary.regional_gi_count} Regional/GI · ` +
      `${summary.generic_count} Generic`
    );
  }

  function renderIndiaOptions(data) {
    const stateSel = document.getElementById("india-state-select");
    const spiceSel = document.getElementById("india-spice-select");
    const summaryEl = document.getElementById("india-dataset-summary");
    if (summaryEl) {
      summaryEl.textContent = data?.dataset_available
        ? formatDatasetSummary(data.summary)
        : (data?.error || "Regional dataset CSV missing or invalid.");
    }
    if (stateSel && Array.isArray(data?.states)) {
      const prev = stateSel.value;
      stateSel.innerHTML = "";
      const ph = document.createElement("option");
      ph.value = "";
      ph.textContent = "Select Indian State / UT...";
      stateSel.appendChild(ph);
      data.states.forEach((st) => {
        const opt = document.createElement("option");
        opt.value = st.name;
        opt.textContent = st.type === "Union Territory" ? `${st.name} (UT)` : st.name;
        stateSel.appendChild(opt);
      });
      stateSel.value = data.states.some((s) => s.name === prev) ? prev : "";
    }
    if (spiceSel && Array.isArray(data?.spices)) {
      const prev = spiceSel.value || "Turmeric Powder";
      spiceSel.innerHTML = "";
      data.spices.forEach((sp) => {
        const opt = document.createElement("option");
        opt.value = sp.name;
        opt.textContent = sp.name;
        spiceSel.appendChild(opt);
      });
      spiceSel.disabled = false;
      spiceSel.value = data.spices.some((s) => s.name === prev) ? prev : (data.spices[0]?.name || "Turmeric Powder");
    }
  }

  function renderIndiaCatalog(catalog) {
    state.indiaCatalog = catalog || null;
    const badge = document.getElementById("india-dataset-badge");
    const summaryEl = document.getElementById("india-dataset-summary");
    const swatchEl = document.getElementById("india-ds-swatch");
    const selEl = document.getElementById("india-ds-selection");
    const varietyEl = document.getElementById("india-ds-variety");
    const srcTypeEl = document.getElementById("india-ds-source-type");
    const rgbEl = document.getElementById("india-ds-rgb");
    const hexEl = document.getElementById("india-ds-hex");
    const compatEl = document.getElementById("india-ds-compat");
    const expEl = document.getElementById("india-ds-explanation");
    const refSwatchEl = document.getElementById("india-ref-swatch");
    const refHexEl = document.getElementById("india-ref-hex");
    const refPropsEl = document.getElementById("india-ref-props");

    if (summaryEl && catalog?.summary) {
      summaryEl.textContent = formatDatasetSummary(catalog.summary);
    }
    if (!badge || !selEl || !varietyEl || !srcTypeEl || !rgbEl || !hexEl || !expEl) return;

    if (!catalog || !catalog.dataset_available || !catalog.found || !catalog.reference) {
      badge.className = catalog && !catalog.dataset_available ? "badge badge-danger" : "badge badge-neutral";
      badge.textContent = catalog && !catalog.dataset_available
        ? "CSV UNAVAILABLE"
        : (catalog ? "NOT FOUND IN CSV" : "SELECT STATE & SPICE");
      if (swatchEl) swatchEl.style.background = "#18181B";
      selEl.textContent = catalog ? `${catalog.state} · ${catalog.spice}` : "—";
      varietyEl.textContent = "—";
      srcTypeEl.textContent = "—";
      rgbEl.textContent = "—";
      hexEl.textContent = "—";
      if (compatEl) compatEl.textContent = "8-bit sRGB (0–255) vs TCS3200 Hz";
      expEl.textContent = catalog?.explanation || "Choose a state and spice to inspect its exact reference RGB colour and regional/GI variety basis.";
      if (refSwatchEl) refSwatchEl.style.background = "#18181B";
      if (refHexEl) refHexEl.textContent = "—";
      if (refPropsEl) refPropsEl.textContent = "CSV proportions: —";
      return;
    }

    const ref = catalog.reference;
    const isRegional = ref.reference_category === "Regional/GI";
    badge.className = isRegional ? "badge badge-ok" : "badge badge-warn";
    badge.textContent = ref.reference_category;

    if (swatchEl) swatchEl.style.background = ref.hex;
    selEl.textContent = `${ref.state_ut} (${ref.type}) · ${ref.spice}`;
    varietyEl.textContent = ref.variety_or_basis;
    srcTypeEl.textContent = `${ref.reference_category} (${ref.source_type})`;
    rgbEl.textContent = `R:${ref.r} / G:${ref.g} / B:${ref.b}`;
    hexEl.textContent = ref.hex;
    if (compatEl) compatEl.textContent = "8-bit sRGB (0–255) · Exploratory proportion comparison";
    expEl.textContent = catalog.explanation || "";

    if (refSwatchEl) refSwatchEl.style.background = ref.hex;
    if (refHexEl) refHexEl.textContent = `${ref.hex} (R:${ref.r} G:${ref.g} B:${ref.b})`;
    if (refPropsEl && Array.isArray(ref.proportions)) {
      refPropsEl.textContent = `CSV proportions: R:${ref.proportions[0].toFixed(3)} G:${ref.proportions[1].toFixed(3)} B:${ref.proportions[2].toFixed(3)}`;
    }
  }

  function renderIndiaPieChart(cmp, opts = {}) {
    const arc = document.getElementById("india-pie-match-arc");
    const gapArc = document.getElementById("india-pie-gap-arc");
    const pctEl = document.getElementById("india-pie-percent");
    const subEl = document.getElementById("india-pie-sublabel");
    const titleEl = document.getElementById("india-match-level-label");
    const badgeEl = document.getElementById("india-match-level-badge");
    const descEl = document.getElementById("india-match-level-desc");
    const dotEl = document.getElementById("india-legend-match-dot");
    const legMatchEl = document.getElementById("india-legend-match");
    const legGapEl = document.getElementById("india-legend-gap");
    const chips = document.querySelectorAll("#india-level-scale .level-chip");

    const r = 72;
    const circumference = 2 * Math.PI * r;

    if (!arc || !pctEl || !subEl || !titleEl || !badgeEl || !descEl) return;

    if (!cmp) {
      arc.style.strokeDasharray = `0 ${circumference.toFixed(2)}`;
      if (gapArc) gapArc.style.strokeDasharray = `${circumference.toFixed(2)} ${circumference.toFixed(2)}`;
      pctEl.textContent = "—";
      subEl.textContent = opts.emptySublabel || "AWAITING SCAN";
      titleEl.textContent = opts.emptyTitle || "Level: Pending Scan";
      badgeEl.className = "badge badge-neutral";
      badgeEl.textContent = opts.emptyBadge || "NOT SCANNED";
      descEl.textContent = opts.emptyDesc || "Select a state and spice, then click SCAN SAMPLE to plot channel-proportion similarity out of 100%.";
      if (dotEl) dotEl.style.background = "#52525B";
      if (legMatchEl) legMatchEl.textContent = "—";
      if (legGapEl) legGapEl.textContent = "—";
      chips.forEach((chip) => chip.classList.remove("is-active"));
      return;
    }

    const score = Math.max(0, Math.min(100, Number(cmp.approximate_reference_similarity_percent || 0)));
    const gap = Math.max(0, Math.round((100 - score) * 10) / 10);
    const fillLen = (score / 100) * circumference;
    const color = cmp.match_color || "#F59E0B";

    arc.style.stroke = color;
    arc.style.strokeDasharray = `${fillLen.toFixed(2)} ${circumference.toFixed(2)}`;
    if (gapArc) {
      gapArc.style.strokeDasharray = `${circumference.toFixed(2)} ${circumference.toFixed(2)}`;
    }

    pctEl.textContent = `${score.toFixed(1)}%`;
    subEl.textContent = opts.isFresh ? "FRESH SCAN" : "STORED SCAN";
    titleEl.textContent = cmp.match_level || "Optical Match Score";
    badgeEl.className = cmp.match_tier === "high"
      ? "badge badge-ok"
      : (cmp.match_tier === "divergent" ? "badge badge-danger" : "badge badge-warn");
    badgeEl.textContent = `${cmp.match_short_level || "SCORED"} · ${score.toFixed(1)}%`;
    descEl.textContent = `${cmp.match_level_description || ""} (${opts.isFresh ? "Live hardware scan" : "Latest stored scan preview"} · NOT_LAB_VALIDATED).`;

    if (dotEl) dotEl.style.background = color;
    if (legMatchEl) legMatchEl.textContent = `${score.toFixed(1)}%`;
    if (legGapEl) legGapEl.textContent = `${gap.toFixed(1)}%`;

    chips.forEach((chip) => {
      chip.classList.toggle("is-active", chip.getAttribute("data-tier") === cmp.match_tier);
    });
  }

  function renderIndiaScanResult(res) {
    state.indiaLastScanResult = res || null;
    if (!res) return;

    if (res.selection) renderIndiaCatalog(res.selection);

    const freshBadge = document.getElementById("india-freshness-badge");
    const scanMeta = document.getElementById("india-scan-meta");
    const valR = document.getElementById("india-val-red");
    const valG = document.getElementById("india-val-green");
    const valB = document.getElementById("india-val-blue");
    const normR = document.getElementById("india-norm-red");
    const normG = document.getElementById("india-norm-green");
    const normB = document.getElementById("india-norm-blue");
    const baseSummary = document.getElementById("india-baseline-summary");
    const liveSwatch = document.getElementById("india-live-swatch");
    const liveHexEl = document.getElementById("india-live-hex");
    const livePropsEl = document.getElementById("india-live-props");

    if (res.scan) {
      const s = res.scan;
      freshBadge.className = res.is_fresh_scan ? "badge badge-ok" : "badge badge-warn";
      freshBadge.textContent = res.is_fresh_scan ? "FRESH SCAN" : "STORED SCAN";
      scanMeta.textContent = `Scan ID: ${s.scan_id} | Device: ${s.device_id} | Received: ${formatTimestamp(s.received_at)}${s.age_seconds !== null && s.age_seconds !== undefined ? ` (${s.age_seconds}s ago)` : ""}`;
      valR.textContent = formatChannelVal(s.raw_rgb.red);
      valG.textContent = formatChannelVal(s.raw_rgb.green);
      valB.textContent = formatChannelVal(s.raw_rgb.blue);
      normR.textContent = `Norm: ${Number(s.normalized_rgb.red).toFixed(3)} (${s.deviation_percent.red >= 0 ? "+" : ""}${Number(s.deviation_percent.red).toFixed(1)}%)`;
      normG.textContent = `Norm: ${Number(s.normalized_rgb.green).toFixed(3)} (${s.deviation_percent.green >= 0 ? "+" : ""}${Number(s.deviation_percent.green).toFixed(1)}%)`;
      normB.textContent = `Norm: ${Number(s.normalized_rgb.blue).toFixed(3)} (${s.deviation_percent.blue >= 0 ? "+" : ""}${Number(s.deviation_percent.blue).toFixed(1)}%)`;
      if (liveSwatch && s.preview_hex) liveSwatch.style.background = s.preview_hex;
      if (liveHexEl) liveHexEl.textContent = `${s.preview_hex || "—"} (Normalized TCS3200 preview)`;
      if (livePropsEl && s.channel_proportions) {
        livePropsEl.textContent = `Live proportions: R:${s.channel_proportions.red.toFixed(3)} G:${s.channel_proportions.green.toFixed(3)} B:${s.channel_proportions.blue.toFixed(3)}`;
      }
      const base = res.baseline_evaluation?.baseline;
      if (base && baseSummary) {
        const tol = res.baseline_evaluation?.tolerance_percent ?? 5.0;
        baseSummary.textContent = `Active baseline: ${base.red} / ${base.green} / ${base.blue} (±${tol}%) · Stability: ${s.stability_status}`;
      }
    } else {
      freshBadge.className = "badge badge-danger";
      freshBadge.textContent = res.scan_status || "NO SCAN";
      scanMeta.textContent = res.freshness_message || "No ESP32 scan available.";
      valR.textContent = "—";
      valG.textContent = "—";
      valB.textContent = "—";
      normR.textContent = "Normalized: —";
      normG.textContent = "Normalized: —";
      normB.textContent = "Normalized: —";
      if (liveSwatch) liveSwatch.style.background = "#18181B";
      if (liveHexEl) liveHexEl.textContent = "—";
      if (livePropsEl) livePropsEl.textContent = "Channel proportions: —";
    }

    const resBadge = document.getElementById("india-result-badge");
    const banner = document.getElementById("india-result-banner");
    const headline = document.getElementById("india-result-headline");
    const expl = document.getElementById("india-result-explanation");
    const selEl = document.getElementById("india-result-selection");
    const simEl = document.getElementById("india-similarity");
    const varEl = document.getElementById("india-res-variety");
    const catEl = document.getElementById("india-res-category");
    const closestEl = document.getElementById("india-closest-match");
    const calEl = document.getElementById("india-cal-status");

    if (selEl) selEl.textContent = `${res.state || "—"} · ${res.spice || "—"}`;
    const ref = res.selection?.reference;
    if (varEl) varEl.textContent = ref ? ref.variety_or_basis : "—";
    if (catEl) catEl.textContent = ref ? `${ref.reference_category} (${ref.source_type})` : "—";

    const activeCmp = res.comparison || res.stored_preview || null;
    banner.classList.remove("is-unavailable", "is-stale", "is-compatible");

    if (res.comparison_status === "APPROXIMATE_COMPARISON_COMPLETE" && activeCmp) {
      resBadge.className = activeCmp.outside_baseline_tolerance ? "badge badge-warn" : "badge badge-ok";
      resBadge.textContent = activeCmp.outside_baseline_tolerance ? "OUTSIDE TOLERANCE" : "COMPARED";
      banner.classList.add(activeCmp.outside_baseline_tolerance ? "is-unavailable" : "is-compatible");
      renderIndiaPieChart(activeCmp, { isFresh: true });
      simEl.textContent = `${activeCmp.approximate_reference_similarity_percent}% · ${activeCmp.match_short_level}`;
      const co = activeCmp.closest_overall_reference;
      closestEl.textContent = co
        ? `${co.state_ut} · ${co.spice} (${co.variety_or_basis}, ${co.approximate_reference_similarity_percent}%)`
        : "—";
      calEl.textContent = activeCmp.outside_baseline_tolerance
        ? `Baseline warning: ${res.scan?.stability_status} (deviation > ±5% default baseline)`
        : "Within ±5% baseline tolerance (Unvalidated exploratory)";
      setWorkflowStep("wf-step-result");
    } else if (!res.is_fresh_scan && activeCmp) {
      resBadge.className = "badge badge-warn";
      resBadge.textContent = "STORED SCAN SCORE";
      banner.classList.add("is-unavailable");
      renderIndiaPieChart(activeCmp, { isFresh: false });
      simEl.textContent = `${activeCmp.approximate_reference_similarity_percent}% · ${activeCmp.match_short_level} (Stored scan)`;
      const co = activeCmp.closest_overall_reference;
      closestEl.textContent = co
        ? `${co.state_ut} · ${co.spice} (${co.variety_or_basis}, ${co.approximate_reference_similarity_percent}%)`
        : "—";
      calEl.textContent = activeCmp.outside_baseline_tolerance
        ? `Stored scan · ${res.scan?.stability_status} (> ±5% default baseline)`
        : "Stored scan · Within ±5% baseline tolerance";
      setWorkflowStep("wf-step-result");
    } else if (res.comparison_status === "INCONCLUSIVE" || res.stored_preview_blocked_reason) {
      resBadge.className = "badge badge-danger";
      resBadge.textContent = "INCONCLUSIVE";
      banner.classList.add("is-stale");
      renderIndiaPieChart(null, {
        emptySublabel: "INCONCLUSIVE",
        emptyTitle: "Level: Calibration Required",
        emptyBadge: "INCONCLUSIVE",
        emptyDesc: res.stored_preview_blocked_reason || res.explanation || "Sensor calibration limits exceeded.",
      });
      simEl.textContent = "Omitted — Sensor calibration required";
      closestEl.textContent = "Inconclusive";
      calEl.textContent = res.scan?.stability_status || "CALIBRATION_LIMIT_EXCEEDED";
      setWorkflowStep("wf-step-result");
    } else if (!res.is_fresh_scan) {
      resBadge.className = "badge badge-danger";
      resBadge.textContent = res.scan_status === "NO_SCAN_AVAILABLE" ? "NO SCAN" : "UNAVAILABLE";
      banner.classList.add("is-stale");
      renderIndiaPieChart(null, {
        emptySublabel: "NO SCAN",
        emptyTitle: "Level: Waiting for Sensor Scan",
        emptyBadge: "NO SCAN",
        emptyDesc: res.freshness_message || "Press ESP32 push button (GPIO 32) to capture a sample.",
      });
      simEl.textContent = "— (Scan required)";
      closestEl.textContent = "—";
      calEl.textContent = res.scan?.stability_status || "WAITING_FOR_FRESH_SCAN";
      setWorkflowStep("wf-step-scan");
    } else {
      resBadge.className = "badge badge-danger";
      resBadge.textContent = "UNAVAILABLE";
      banner.classList.add("is-stale");
      renderIndiaPieChart(null, {
        emptySublabel: "UNAVAILABLE",
        emptyTitle: "Level: Reference Unavailable",
        emptyBadge: "MISSING",
        emptyDesc: res.explanation || "Selected state/spice combination not available in CSV.",
      });
      simEl.textContent = "N/A";
      closestEl.textContent = "—";
      calEl.textContent = res.scan?.stability_status || "REFERENCE_MISSING";
      setWorkflowStep("wf-step-result");
    }

    headline.textContent = res.headline || "READY";
    expl.textContent = res.explanation || "";
  }

  async function refreshIndiaCatalog(signal) {
    const stateVal = document.getElementById("india-state-select")?.value || "";
    const spiceVal = document.getElementById("india-spice-select")?.value || "";
    const seq = ++state.indiaCatalogSeq;
    if (state.indiaCatalogController) {
      state.indiaCatalogController.abort();
      state.indiaCatalogController = null;
    }

    if (!stateVal || !spiceVal) {
      renderIndiaCatalog(null);
      setWorkflowStep(stateVal ? "wf-step-spice" : "wf-step-state");
      return;
    }

    const controller = new AbortController();
    state.indiaCatalogController = controller;
    if (signal) {
      if (signal.aborted) controller.abort();
      else signal.addEventListener("abort", () => controller.abort(), { once: true });
    }

    setWorkflowStep("wf-step-scan");
    try {
      const qs = new URLSearchParams({ state: stateVal, spice: spiceVal });
      const catalog = await fetchJsonNoStore(`/api/spice-intelligence/catalog?${qs.toString()}`, controller.signal);
      if (seq !== state.indiaCatalogSeq) return;
      renderIndiaCatalog(catalog);
    } catch (err) {
      if (err && err.name === "AbortError") return;
      if (seq !== state.indiaCatalogSeq) return;
      renderIndiaCatalog(null);
      const expEl = document.getElementById("india-ds-explanation");
      if (expEl) expEl.textContent = `Failed to inspect dataset catalog: ${err.message}`;
    } finally {
      if (state.indiaCatalogController === controller) {
        state.indiaCatalogController = null;
      }
    }
  }

  async function refreshIndiaView(signal) {
    if (!state.indiaOptionsLoaded) {
      try {
        const opts = await fetchJsonNoStore("/api/spice-intelligence/options", signal);
        renderIndiaOptions(opts);
        state.indiaOptionsLoaded = true;
      } catch (err) {
        console.error("Failed to load India Spice Intelligence options:", err);
      }
    }
    await refreshIndiaCatalog(signal);
    updateIndiaReadyHint();
  }

  async function triggerIndiaSpiceScan() {
    const stateVal = document.getElementById("india-state-select")?.value || "";
    const spiceVal = document.getElementById("india-spice-select")?.value || "";
    const btn = document.getElementById("india-scan-btn");
    const btnLabel = document.getElementById("india-scan-btn-label");

    if (!stateVal || !spiceVal) {
      const banner = document.getElementById("india-result-banner");
      const headline = document.getElementById("india-result-headline");
      const expl = document.getElementById("india-result-explanation");
      if (banner && headline && expl) {
        banner.classList.remove("is-compatible", "is-stale");
        banner.classList.add("is-unavailable");
        headline.textContent = "SELECT STATE AND SPICE FIRST";
        expl.textContent = "Choose an Indian State/UT and Spice above before clicking SCAN SAMPLE.";
      }
      setWorkflowStep("wf-step-state");
      return;
    }

    if (btn) btn.disabled = true;
    if (btnLabel) btnLabel.textContent = "SCANNING...";
    setWorkflowStep("wf-step-compare");
    try {
      const res = await fetch("/api/spice-intelligence/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json", "Accept": "application/json" },
        body: JSON.stringify({
          state: stateVal,
          spice: spiceVal,
          last_consumed_row_id: state.indiaLastEvaluatedRowId,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.error || `HTTP ${res.status}`);
      }
      if (data.is_fresh_scan && data.scan?.row_id) {
        state.indiaLastEvaluatedRowId = data.scan.row_id;
      }
      renderIndiaScanResult(data);
      updateIndiaReadyHint();
    } catch (err) {
      const headline = document.getElementById("india-result-headline");
      const expl = document.getElementById("india-result-explanation");
      if (headline) headline.textContent = "SCAN REQUEST FAILED";
      if (expl) expl.textContent = err.message || "Unable to evaluate scan.";
    } finally {
      if (btn) btn.disabled = false;
      if (btnLabel) btnLabel.textContent = "SCAN SAMPLE";
    }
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

    const showBusyIndicator = trigger !== "poll";
    if (showBusyIndicator) {
      setLoadingState(true);
    }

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
      } else if (state.activeView === "india") {
        updateIndiaReadyHint();
        if (trigger === "manual") {
          await refreshIndiaView(controller.signal);
        }
      }

      state.lastRefreshedAt = new Date();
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
        if (state.isRefreshing) {
          setLoadingState(false);
        }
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

  function toggleHistoryPanel() {
    const panel = document.getElementById("history-panel");
    const tableWrap = document.getElementById("history-table-wrap");
    const btn = document.getElementById("history-toggle-btn");
    if (!panel || !tableWrap || !btn) return;
    const nextCollapsed = !tableWrap.hidden;
    tableWrap.hidden = nextCollapsed;
    panel.classList.toggle("is-collapsed", nextCollapsed);
    btn.setAttribute("aria-expanded", nextCollapsed ? "false" : "true");
    const actionLabel = nextCollapsed ? "Expand Scan History" : "Collapse Scan History";
    btn.setAttribute("aria-label", actionLabel);
    btn.setAttribute("title", actionLabel);
  }

  // Wire listeners
  document.getElementById("refresh-btn").addEventListener("click", () => refreshAll({ trigger: "manual" }));
  document.getElementById("error-retry-btn").addEventListener("click", () => refreshAll({ trigger: "manual" }));
  document.getElementById("auto-poll-btn").addEventListener("click", toggleAutoPolling);
  document.getElementById("clear-filters-btn").addEventListener("click", clearFilters);
  document.getElementById("history-toggle-btn")?.addEventListener("click", toggleHistoryPanel);
  document.getElementById("dist-filter").addEventListener("change", () => refreshAll({ trigger: "filter" }));
  document.getElementById("search-input").addEventListener("input", () => {
    if (state.searchTimerId) clearTimeout(state.searchTimerId);
    state.searchTimerId = setTimeout(() => refreshAll({ trigger: "filter" }), SEARCH_DEBOUNCE_MS);
  });

  // View tab listeners (tab-turmeric, tab-calibration, tab-india)
  ["turmeric", "calibration", "india"].forEach((view) => {
    const btn = document.getElementById(`tab-${view}`);
    if (btn) btn.addEventListener("click", () => switchView(view));
  });

  // India Spice Intelligence listeners
  async function handleIndiaSelectionChange() {
    await refreshIndiaCatalog();
    const stateVal = document.getElementById("india-state-select")?.value || "";
    const spiceVal = document.getElementById("india-spice-select")?.value || "";
    if (stateVal && spiceVal && state.indiaLastScanResult) {
      await triggerIndiaSpiceScan();
    }
  }
  document.getElementById("india-state-select")?.addEventListener("change", handleIndiaSelectionChange);
  document.getElementById("india-spice-select")?.addEventListener("change", handleIndiaSelectionChange);
  document.getElementById("india-scan-btn")?.addEventListener("click", triggerIndiaSpiceScan);
  document.getElementById("india-restore-baseline-btn")?.addEventListener("click", async () => {
    try {
      const res = await fetch("/api/calibration/baseline/reset", { method: "POST" });
      if (res.ok) {
        const data = await res.json();
        const b = data.baseline;
        const baseSummary = document.getElementById("india-baseline-summary");
        if (b && baseSummary) {
          baseSummary.textContent = `Active baseline restored: ${b.red_baseline} / ${b.green_baseline} / ${b.blue_baseline} (±${b.tolerance_percent}%)`;
        }
        await refreshCalibrationView();
      }
    } catch (err) {
      console.error("Failed to restore default baseline:", err);
    }
  });

  // Baseline Calibration UI listeners
  document.getElementById("base-config-form")?.addEventListener("submit", saveBaselineConfig);
  document.getElementById("base-reset-btn")?.addEventListener("click", resetBaselineConfig);

  // Calibration Session UI listeners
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
    refreshCalibrationView();
  });
  document.getElementById("cal-type-filter")?.addEventListener("change", () => refreshCalibrationView());

  window.addEventListener("resize", () => {
    drawBarChart(true);
    drawTrendChart(true);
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

  // Detect URL path /calibration or /india
  const path = window.location.pathname.toLowerCase();
  if (path.includes("calibration")) state.activeView = "calibration";
  else if (path.includes("india")) state.activeView = "india";

  const initialAutoBtn = document.getElementById("auto-poll-btn");
  if (initialAutoBtn) {
    initialAutoBtn.textContent = state.autoPollEnabled ? "Auto: 1s ON" : "Auto: PAUSED";
  }

  switchView(state.activeView);
  refreshAll({ trigger: "init" });
})();
