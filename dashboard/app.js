/* AirGuard IoT Dashboard Client (REST + WebSocket + Chart.js)
 * Implements Sections 9, 10, 11 of spec.md.
 */

const state = {
  token: sessionStorage.getItem("ag_token") || "",
  username: sessionStorage.getItem("ag_username") || "",
  role: sessionStorage.getItem("ag_role") || "",
  devices: [],
  selectedDeviceId: "",
  activeTab: "overview",
  ws: null,
  wsReconnectDelay: 1000,
  wsReconnectTimer: null,
  pendingCommandId: null,
  pendingCommandTarget: null,
  pendingCommandTimer: null,
  gasChart: null,
  envChart: null,
  chartTimestamps: [],
};

// --- Helpers ---

function isAdmin() {
  return state.role === "admin";
}

function formatVnTime(isoStr) {
  if (!isoStr) return "-";
  const d = new Date(isoStr);
  if (Number.isNaN(d.getTime())) return isoStr;
  return d.toLocaleString("vi-VN", {
    timeZone: "Asia/Ho_Chi_Minh",
    hour12: false,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function formatChartLabel(isoStr) {
  if (!isoStr) return "";
  const d = new Date(isoStr);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleTimeString("vi-VN", {
    timeZone: "Asia/Ho_Chi_Minh",
    hour12: false,
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function levelPill(level) {
  const lv = (level || "normal").toLowerCase();
  if (lv === "danger") return '<span class="pill pill-danger">DANGER</span>';
  if (lv === "warning") return '<span class="pill pill-warn">WARNING</span>';
  return '<span class="pill pill-ok">NORMAL</span>';
}

function escapeHtml(text) {
  const div = document.createElement("div");
  div.textContent = text == null ? "" : String(text);
  return div.innerHTML;
}

async function apiFetch(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (state.token) {
    headers["Authorization"] = `Bearer ${state.token}`;
  }
  if (options.body && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }

  const resp = await fetch(path, { ...options, headers });
  if (resp.status === 401 && path !== "/api/auth/login") {
    logout();
    throw new Error("Phiên đăng nhập đã hết hạn");
  }
  const contentType = resp.headers.get("content-type") || "";
  const data = contentType.includes("application/json") ? await resp.json() : await resp.text();
  return { status: resp.status, ok: resp.ok, data };
}

// --- Auth & Navigation ---

function saveSession(token, username, role) {
  state.token = token;
  state.username = username;
  state.role = role;
  sessionStorage.setItem("ag_token", token);
  sessionStorage.setItem("ag_username", username);
  sessionStorage.setItem("ag_role", role);
}

function logout() {
  if (state.ws) {
    state.ws.close();
    state.ws = null;
  }
  clearTimeout(state.wsReconnectTimer);
  clearTimeout(state.pendingCommandTimer);
  state.token = "";
  state.username = "";
  state.role = "";
  sessionStorage.clear();

  document.getElementById("app-view").classList.add("hidden");
  document.getElementById("login-view").classList.remove("hidden");
}

const TAB_TITLES = {
  overview: "Tổng quan",
  detail: "Thiết bị & Điều khiển",
  alerts: "Cảnh báo",
  commands: "Lịch sử lệnh",
};

function switchTab(tabName) {
  if (!tabName) return;
  state.activeTab = tabName;
  document.querySelectorAll(".tab-btn[data-tab]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === tabName);
  });
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    panel.classList.toggle("hidden", panel.id !== `tab-${tabName}`);
  });
  const bc = document.getElementById("breadcrumb-current");
  if (bc) bc.textContent = TAB_TITLES[tabName] || tabName;
  const sidebar = document.getElementById("sidebar");
  if (sidebar) sidebar.classList.remove("is-open");

  if (tabName === "overview") {
    renderOverview();
  } else if (tabName === "detail") {
    renderDeviceDetail();
    if (state.selectedDeviceId) {
      loadTelemetryHistory();
    }
  } else if (tabName === "alerts") {
    loadAlerts();
  } else if (tabName === "commands") {
    loadCommands();
  }
}

// --- System Health Banner (Section 10 & 11) ---

function updateServiceBar(statusElId, barElId, statusVal) {
  const st = document.getElementById(statusElId);
  const bar = document.getElementById(barElId);
  if (!st || !bar) return;
  const val = (statusVal || "down").toLowerCase();
  st.textContent = val;
  bar.classList.remove("is-up", "is-pending", "is-down");
  if (val === "up") bar.classList.add("is-up");
  else if (val === "pending") bar.classList.add("is-pending");
  else bar.classList.add("is-down");
}

function renderSystemHealth(health) {
  const banner = document.getElementById("system-banner");
  const textEl = document.getElementById("system-banner-text");
  const issues = [];
  if (health.mqtt !== "up") issues.push(`MQTT: ${health.mqtt}`);
  if (health.db !== "up") issues.push(`SQL Server: ${health.db}`);
  if (health.telegram !== "up") issues.push(`Telegram: ${health.telegram}`);

  if (issues.length > 0) {
    textEl.textContent = issues.join(" | ");
    banner.classList.remove("hidden");
  } else {
    banner.classList.add("hidden");
  }

  updateServiceBar("svc-db-status", "svc-db-bar", health.db);
  updateServiceBar("svc-mqtt-status", "svc-mqtt-bar", health.mqtt);
  updateServiceBar("svc-tg-status", "svc-tg-bar", health.telegram);
}

async function loadSystemHealth() {
  try {
    const res = await apiFetch("/api/system/health");
    if (res.ok) renderSystemHealth(res.data);
  } catch (err) {
    console.warn("Failed to load health", err);
  }
}

// --- Devices Overview & Detail ---

async function loadDevices() {
  const res = await apiFetch("/api/devices");
  if (!res.ok) return;
  state.devices = res.data;

  if (!state.selectedDeviceId && state.devices.length > 0) {
    state.selectedDeviceId = state.devices[0].deviceId;
  }
  populateDeviceSelects();
  renderOverview();
  if (state.activeTab === "detail") {
    renderDeviceDetail();
  }
}

function populateDeviceSelects() {
  const selects = [
    document.getElementById("detail-device-select"),
    document.getElementById("cmd-device-select"),
  ];
  selects.forEach((sel) => {
    const prev = state.selectedDeviceId;
    sel.innerHTML = "";
    state.devices.forEach((d) => {
      const opt = document.createElement("option");
      opt.value = d.deviceId;
      opt.textContent = `${d.name} (${d.deviceId})`;
      sel.appendChild(opt);
    });
    if (prev && state.devices.some((d) => d.deviceId === prev)) {
      sel.value = prev;
    }
  });
}

function renderOverview() {
  const total = state.devices.length;
  const online = state.devices.filter((d) => d.isOnline).length;
  const offline = total - online;
  const elTotal = document.getElementById("ov-dev-total");
  const elOnline = document.getElementById("ov-dev-online");
  const elOffline = document.getElementById("ov-dev-offline");
  if (elTotal) elTotal.textContent = String(total);
  if (elOnline) elOnline.textContent = String(online);
  if (elOffline) elOffline.textContent = String(offline);

  const grid = document.getElementById("device-grid");
  if (state.devices.length === 0) {
    grid.innerHTML = '<div class="card">Chưa có thiết bị nào.</div>';
    return;
  }

  grid.innerHTML = state.devices
    .map((d) => {
      const onlinePill = d.isOnline
        ? '<span class="pill pill-ok">Online</span>'
        : '<span class="pill pill-danger">Offline</span>';
      const gas = d.latest ? d.latest.gas : "-";
      const mq2 = d.latest && d.latest.mq2 != null ? d.latest.mq2 : "-";
      const temp = d.latest && d.latest.temp != null ? `${d.latest.temp}°C` : "-";
      const hum = d.latest && d.latest.hum != null ? `${d.latest.hum}%` : "-";
      const lv = d.latest ? levelPill(d.latest.level) : levelPill("normal");
      const deleteBtnHtml = isAdmin()
        ? `<div class="device-card-foot"><button type="button" class="btn btn-danger-outline btn-sm delete-device-btn" data-device-id="${escapeHtml(d.deviceId)}" data-device-name="${escapeHtml(d.name)}">Xóa thiết bị</button></div>`
        : "";
      return `
        <div class="device-card" data-device-id="${escapeHtml(d.deviceId)}">
          <div class="device-card-head">
            <div>
              <div class="device-card-title">${escapeHtml(d.name)}</div>
              <div class="device-card-sub">${escapeHtml(d.deviceId)} • ${escapeHtml(d.location || "Chưa đặt vị trí")}</div>
            </div>
            ${onlinePill}
          </div>
          <div>${lv}</div>
          <div class="device-metrics">
            <div><strong>MQ-135:</strong> ${escapeHtml(gas)}</div>
            <div><strong>MQ-2:</strong> ${escapeHtml(mq2)}</div>
            <div><strong>Quạt / Còi:</strong> ${d.fanOn ? "Bật" : "Tắt"} / ${d.buzzerOn ? "Kêu" : "Tắt"}</div>
            <div><strong>Chế độ:</strong> ${escapeHtml(d.mode.toUpperCase())}</div>
            <div><strong>T/H:</strong> ${escapeHtml(temp)} / ${escapeHtml(hum)}</div>
          </div>
          ${deleteBtnHtml}
        </div>
      `;
    })
    .join("");

  grid.querySelectorAll(".delete-device-btn").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      deleteDeviceById(btn.dataset.deviceId, btn.dataset.deviceName, btn);
    });
  });

  grid.querySelectorAll(".device-card").forEach((card) => {
    card.addEventListener("click", () => {
      state.selectedDeviceId = card.dataset.deviceId;
      populateDeviceSelects();
      switchTab("detail");
    });
  });
}

async function deleteDeviceById(deviceId, deviceName, triggerBtn = null) {
  if (!deviceId || !isAdmin()) return;
  const ok = window.confirm(
    `Bạn có chắc muốn xóa thiết bị "${deviceName || deviceId}" (${deviceId})?\nToàn bộ dữ liệu cảm biến, cảnh báo và lệnh của thiết bị này cũng sẽ bị xóa.`
  );
  if (!ok) return;

  if (triggerBtn) {
    triggerBtn.disabled = true;
    triggerBtn.textContent = "⏳ Đang xóa...";
  }
  try {
    const res = await apiFetch(`/api/devices/${encodeURIComponent(deviceId)}`, {
      method: "DELETE",
    });
    if (!res.ok) {
      showToast(`Lỗi xóa thiết bị (${res.status}): ${res.data?.detail || "Thất bại"}`, "err");
      if (triggerBtn) {
        triggerBtn.disabled = false;
        triggerBtn.textContent = "Xóa thiết bị";
      }
      return;
    }
    showToast(`✓ Đã xóa thiết bị ${deviceName || deviceId}`, "ok");
    if (state.selectedDeviceId === deviceId) {
      state.selectedDeviceId = "";
    }
    await Promise.all([loadDevices(), loadAlerts()]);
    if (state.activeTab === "detail") {
      renderDeviceDetail();
    }
  } catch (err) {
    showToast(`Lỗi kết nối: ${err.message}`, "err");
    if (triggerBtn) {
      triggerBtn.disabled = false;
      triggerBtn.textContent = "Xóa thiết bị";
    }
  }
}

function getSelectedDevice() {
  return state.devices.find((d) => d.deviceId === state.selectedDeviceId) || null;
}

function showToast(message, tone = "ok") {
  const container = document.getElementById("toast-container");
  if (!container) return;
  const el = document.createElement("div");
  el.className = `toast toast-${tone}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => {
    el.remove();
  }, 3200);
}

function setFeedback(elId, message, tone = "info") {
  const el = document.getElementById(elId);
  if (!el) return;
  if (!message) {
    el.textContent = "";
    el.className = "feedback-banner hidden";
    return;
  }
  el.textContent = message;
  el.className = `feedback-banner feedback-${tone}`;
}

async function runButtonAction(btn, loadingText, doneText, asyncFn) {
  if (!btn || btn.disabled) return;
  const originalText = btn.dataset.origText || btn.textContent;
  btn.dataset.origText = originalText;
  btn.disabled = true;
  btn.classList.add("btn-loading");
  btn.textContent = loadingText;
  try {
    await asyncFn();
    btn.classList.remove("btn-loading");
    btn.classList.add("btn-success-flash");
    btn.textContent = doneText;
    setTimeout(() => {
      btn.classList.remove("btn-success-flash");
      btn.textContent = originalText;
      btn.disabled = false;
    }, 1100);
  } catch (err) {
    btn.classList.remove("btn-loading");
    btn.textContent = originalText;
    btn.disabled = false;
    showToast(`Lỗi thao tác: ${err.message}`, "err");
  }
}

function renderDeviceDetail() {
  const dev = getSelectedDevice();
  const btnAuto = document.getElementById("btn-mode-auto");
  const btnManual = document.getElementById("btn-mode-manual");
  const btnFanOn = document.getElementById("btn-fan-on");
  const btnFanOff = document.getElementById("btn-fan-off");
  const btnBuzzerOn = document.getElementById("btn-buzzer-on");
  const btnBuzzerOff = document.getElementById("btn-buzzer-off");
  const btnSilenceManual = document.getElementById("btn-silence-manual");
  const badgeMode = document.getElementById("badge-current-mode");
  const badgeFan = document.getElementById("badge-current-fan");
  const badgeBuzzer = document.getElementById("badge-current-buzzer");
  const viewerHint = document.getElementById("viewer-hint");

  const resetBtnClasses = (b) => {
    if (!b) return;
    b.classList.remove(
      "btn-active",
      "btn-state-auto",
      "btn-state-manual",
      "btn-state-fan-on",
      "btn-state-fan-off",
      "btn-loading",
      "btn-locked"
    );
  };
  [btnAuto, btnManual, btnFanOn, btnFanOff, btnBuzzerOn, btnBuzzerOff, btnSilenceManual].forEach(resetBtnClasses);

  const delDetailBtn = document.getElementById("delete-detail-device-btn");
  if (delDetailBtn) delDetailBtn.disabled = !isAdmin() || !dev;

  const setTxt = (id, txt) => {
    const el = document.getElementById(id);
    if (el) el.textContent = txt;
  };

  if (!dev) {
    setTxt("hero-device-name", "Chưa chọn thiết bị");
    setTxt("hero-device-id", "ID: -");
    setTxt("hero-device-loc", "Vị trí: -");
    setTxt("hero-last-seen", "Cập nhật: -");
    document.getElementById("detail-online").textContent = "-";
    document.getElementById("detail-level").textContent = "-";
    document.getElementById("detail-gas").textContent = "-";
    document.getElementById("detail-mq2").textContent = "-";
    setTxt("detail-temp", "-");
    setTxt("detail-hum", "-");
    setTxt("kpi-mq135-range", "Ngưỡng: -");
    setTxt("kpi-mq2-range", "Ngưỡng: -");
    setTxt("kpi-temp-range", "Ngưỡng: -");
    setTxt("kpi-hum-range", "Ngưỡng: -");
    document.getElementById("detail-dht").textContent = "-";
    if (badgeMode) {
      badgeMode.textContent = "Mode: -";
      badgeMode.className = "pill pill-neutral";
    }
    if (badgeFan) {
      badgeFan.textContent = "Quạt: -";
      badgeFan.className = "pill pill-neutral";
    }
    if (badgeBuzzer) {
      badgeBuzzer.textContent = "Còi: -";
      badgeBuzzer.className = "pill pill-neutral";
    }
    btnAuto.textContent = "Auto";
    btnManual.textContent = "Manual";
    btnFanOn.textContent = "Bật quạt";
    btnFanOff.textContent = "Tắt quạt";
    if (btnBuzzerOn) btnBuzzerOn.textContent = "Bật còi";
    if (btnBuzzerOff) btnBuzzerOff.textContent = "Tắt còi";
    [btnAuto, btnManual, btnFanOn, btnFanOff, btnBuzzerOn, btnBuzzerOff, btnSilenceManual].forEach((b) => {
      if (b) b.disabled = true;
    });
    document.getElementById("btn-save-thresholds").disabled = true;
    viewerHint.textContent = "Chưa có thiết bị nào. Vào Trang chủ bấm '+ Thêm thiết bị' để tạo thiết bị mới.";
    return;
  }

  setTxt("hero-device-name", dev.name || dev.deviceId);
  setTxt("hero-device-id", `ID: ${dev.deviceId}`);
  setTxt("hero-device-loc", `Vị trí: ${dev.location || "Chưa đặt"}`);
  setTxt("hero-last-seen", `Cập nhật: ${dev.lastSeenAt ? formatVnTime(dev.lastSeenAt) : "Chưa có"}`);

  document.getElementById("detail-online").innerHTML = dev.isOnline
    ? '<span class="pill pill-ok">● Online</span>'
    : '<span class="pill pill-danger">○ Offline</span>';
  const curLevel = dev.latest?.level || "normal";
  let triggerText = "";
  if (curLevel !== "normal" && dev.latest) {
    const reasons = [];
    if (dev.latest.gas >= dev.thresholds.warn) reasons.push(`MQ-135 (${dev.latest.gas})`);
    if (dev.latest.mq2 != null && dev.latest.mq2 >= (dev.thresholds.mq2Warn ?? 300)) reasons.push(`MQ-2 (${dev.latest.mq2})`);
    if (dev.latest.temp != null && dev.latest.temp >= (dev.thresholds.tempWarn ?? 35)) reasons.push(`Nhiệt độ (${dev.latest.temp}°C)`);
    if (dev.latest.hum != null && dev.latest.hum >= (dev.thresholds.humWarn ?? 85)) reasons.push(`Độ ẩm (${dev.latest.hum}%)`);
    if (reasons.length > 0) {
      triggerText = ` <span class="tb-kpi-sub">(${escapeHtml(reasons.join(", "))})</span>`;
    }
  }
  document.getElementById("detail-level").innerHTML = levelPill(curLevel) + triggerText;
  document.getElementById("detail-gas").textContent = dev.latest ? String(dev.latest.gas) : "-";
  document.getElementById("detail-mq2").textContent =
    dev.latest && dev.latest.mq2 != null ? String(dev.latest.mq2) : "-";
  setTxt("detail-temp", dev.latest && dev.latest.temp != null ? String(dev.latest.temp) : "-");
  setTxt("detail-hum", dev.latest && dev.latest.hum != null ? String(dev.latest.hum) : "-");
  setTxt("kpi-mq135-range", `W:${dev.thresholds.warn} / D:${dev.thresholds.danger}`);
  setTxt(
    "kpi-mq2-range",
    `W:${dev.thresholds.mq2Warn ?? 300} / D:${dev.thresholds.mq2Danger ?? 500}`
  );
  setTxt(
    "kpi-temp-range",
    `W:${dev.thresholds.tempWarn ?? 35} / D:${dev.thresholds.tempDanger ?? 45}°C`
  );
  setTxt(
    "kpi-hum-range",
    `W:${dev.thresholds.humWarn ?? 85} / D:${dev.thresholds.humDanger ?? 95}%`
  );
  document.getElementById("detail-dht").textContent =
    dev.latest && dev.latest.temp != null
      ? `${dev.latest.temp}°C / ${dev.latest.hum ?? "-"}%`
      : "-";

  if (badgeMode) {
    badgeMode.textContent = dev.mode === "auto" ? "Mode: AUTO" : "Mode: MANUAL";
    badgeMode.className = dev.mode === "auto" ? "pill pill-ok" : "pill pill-warn";
  }
  if (badgeFan) {
    badgeFan.textContent = dev.fanOn ? "Quạt: ĐANG BẬT" : "Quạt: ĐANG TẮT";
    badgeFan.className = dev.fanOn ? "pill pill-ok" : "pill pill-neutral";
  }
  if (badgeBuzzer) {
    badgeBuzzer.textContent = dev.buzzerOn ? "Còi: ĐANG KÊU" : "Còi: ĐANG TẮT";
    badgeBuzzer.className = dev.buzzerOn ? "pill pill-danger" : "pill pill-neutral";
  }

  // Control buttons state & RBAC (Section 11)
  const admin = isAdmin();
  const sending = Boolean(state.pendingCommandId);
  const target = state.pendingCommandTarget;
  const canControl = admin && dev.isOnline && !sending;

  // Auto / Manual button explicit visual states
  if (sending && target === "mode:auto") {
    btnAuto.classList.add("btn-loading");
    btnAuto.textContent = "Đang chuyển...";
  } else if (dev.mode === "auto") {
    btnAuto.classList.add("btn-state-auto");
    btnAuto.textContent = "Auto (Bật)";
  } else {
    btnAuto.textContent = "Auto";
  }

  if (sending && target === "mode:manual") {
    btnManual.classList.add("btn-loading");
    btnManual.textContent = "Đang chuyển...";
  } else if (dev.mode === "manual") {
    btnManual.classList.add("btn-state-manual");
    btnManual.textContent = "Manual (Bật)";
  } else {
    btnManual.textContent = "Manual";
  }

  btnAuto.disabled = !canControl;
  btnManual.disabled = !canControl;

  // Fan buttons locked when Auto (Section 11)
  const fanLockedByAuto = dev.mode !== "manual";
  const fanEnabled = canControl && !fanLockedByAuto;

  if (sending && target === "fan:on") {
    btnFanOn.classList.add("btn-loading");
    btnFanOn.textContent = "Đang bật...";
  } else if (dev.fanOn === true) {
    btnFanOn.classList.add("btn-state-fan-on");
    btnFanOn.textContent = "Đang bật";
  } else if (fanLockedByAuto) {
    btnFanOn.classList.add("btn-locked");
    btnFanOn.textContent = "Bật";
  } else {
    btnFanOn.textContent = "Bật";
  }

  if (sending && target === "fan:off") {
    btnFanOff.classList.add("btn-loading");
    btnFanOff.textContent = "Đang tắt...";
  } else if (dev.fanOn === false) {
    btnFanOff.classList.add("btn-state-fan-off");
    btnFanOff.textContent = "Đang tắt";
  } else if (fanLockedByAuto) {
    btnFanOff.classList.add("btn-locked");
    btnFanOff.textContent = "Tắt";
  } else {
    btnFanOff.textContent = "Tắt";
  }

  btnFanOn.disabled = !fanEnabled;
  btnFanOff.disabled = !fanEnabled;

  // Buzzer buttons (unlocked in Manual mode)
  if (btnBuzzerOn && btnBuzzerOff) {
    if (sending && target === "buzzer:on") {
      btnBuzzerOn.classList.add("btn-loading");
      btnBuzzerOn.textContent = "Đang bật...";
    } else if (dev.buzzerOn === true) {
      btnBuzzerOn.classList.add("btn-state-fan-on");
      btnBuzzerOn.textContent = "Đang bật";
    } else if (fanLockedByAuto) {
      btnBuzzerOn.classList.add("btn-locked");
      btnBuzzerOn.textContent = "Bật";
    } else {
      btnBuzzerOn.textContent = "Bật";
    }

    if (sending && target === "buzzer:off") {
      btnBuzzerOff.classList.add("btn-loading");
      btnBuzzerOff.textContent = "Đang tắt...";
    } else if (dev.buzzerOn === false) {
      btnBuzzerOff.classList.add("btn-state-fan-off");
      btnBuzzerOff.textContent = "Đang tắt";
    } else if (fanLockedByAuto) {
      btnBuzzerOff.classList.add("btn-locked");
      btnBuzzerOff.textContent = "Tắt";
    } else {
      btnBuzzerOff.textContent = "Tắt";
    }

    btnBuzzerOn.disabled = !fanEnabled;
    btnBuzzerOff.disabled = !fanEnabled;
  }

  if (btnSilenceManual) {
    btnSilenceManual.disabled = !canControl;
    if (sending && target === "silence") {
      btnSilenceManual.classList.add("btn-loading");
      btnSilenceManual.textContent = "Đang tắt còi & quạt...";
    } else {
      btnSilenceManual.textContent = "Chuyển Manual & Tắt còi + quạt ngay";
    }
  }

  if (!admin) {
    viewerHint.textContent = "Bạn đang đăng nhập quyền Viewer (chỉ xem, không điều khiển).";
  } else if (!dev.isOnline) {
    viewerHint.textContent = "Thiết bị đang Offline — nút điều khiển tạm khóa cho đến khi thiết bị kết nối lại.";
  } else if (fanLockedByAuto) {
    viewerHint.textContent = "Đang ở chế độ Auto — bấm 'Manual' hoặc nút Tắt khẩn cấp để tắt còi/quạt thủ công.";
  } else {
    viewerHint.textContent = "Đang ở chế độ Manual — bạn có thể Bật/Tắt riêng Quạt và Còi ngay cả khi mức báo động chưa giảm.";
  }

  // Threshold config & configStatus (Section 11)
  const warnInput = document.getElementById("input-warn");
  const dangerInput = document.getElementById("input-danger");
  const mq2WarnInput = document.getElementById("input-mq2-warn");
  const mq2DangerInput = document.getElementById("input-mq2-danger");
  const tempWarnInput = document.getElementById("input-temp-warn");
  const tempDangerInput = document.getElementById("input-temp-danger");
  const humWarnInput = document.getElementById("input-hum-warn");
  const humDangerInput = document.getElementById("input-hum-danger");
  if (document.activeElement !== warnInput) warnInput.value = dev.thresholds.warn;
  if (document.activeElement !== dangerInput) dangerInput.value = dev.thresholds.danger;
  if (document.activeElement !== mq2WarnInput) mq2WarnInput.value = dev.thresholds.mq2Warn ?? 300;
  if (document.activeElement !== mq2DangerInput) mq2DangerInput.value = dev.thresholds.mq2Danger ?? 500;
  if (tempWarnInput && document.activeElement !== tempWarnInput) tempWarnInput.value = dev.thresholds.tempWarn ?? 35;
  if (tempDangerInput && document.activeElement !== tempDangerInput) tempDangerInput.value = dev.thresholds.tempDanger ?? 45;
  if (humWarnInput && document.activeElement !== humWarnInput) humWarnInput.value = dev.thresholds.humWarn ?? 85;
  if (humDangerInput && document.activeElement !== humDangerInput) humDangerInput.value = dev.thresholds.humDanger ?? 95;
  warnInput.disabled = !admin;
  dangerInput.disabled = !admin;
  mq2WarnInput.disabled = !admin;
  mq2DangerInput.disabled = !admin;
  if (tempWarnInput) tempWarnInput.disabled = !admin;
  if (tempDangerInput) tempDangerInput.disabled = !admin;
  if (humWarnInput) humWarnInput.disabled = !admin;
  if (humDangerInput) humDangerInput.disabled = !admin;
  document.getElementById("btn-save-thresholds").disabled = !admin;

  const pill = document.getElementById("config-status-pill");
  if (dev.configStatus === "applied") {
    pill.textContent = "Đã áp dụng";
    pill.className = "pill pill-ok";
  } else {
    pill.textContent = "Đang chờ thiết bị";
    pill.className = "pill pill-warn";
  }

  document.getElementById("config-version-info").textContent =
    `Phiên bản cấu hình: server v${dev.configVersion} | thiết bị đã áp dụng: ${
      dev.configAppliedVersion != null ? "v" + dev.configAppliedVersion : "chưa xác nhận"
    }`;
}

// --- Commands (Section 11: "Đang gửi" + lock, after 5s "Thiết bị không phản hồi") ---

async function sendControlCommand(body, targetKey = null) {
  const dev = getSelectedDevice();
  if (!dev || !isAdmin()) return;

  setFeedback("cmd-feedback", "⏳ Đang gửi lệnh xuống thiết bị...", "info");
  state.pendingCommandId = "pending";
  state.pendingCommandTarget = targetKey;
  renderDeviceDetail();

  try {
    const res = await apiFetch(`/api/devices/${encodeURIComponent(dev.deviceId)}/commands`, {
      method: "POST",
      body: JSON.stringify(body),
    });

    if (!res.ok) {
      state.pendingCommandId = null;
      state.pendingCommandTarget = null;
      const msg = `Lỗi (${res.status}): ${res.data?.detail || "Không thể gửi lệnh"}`;
      setFeedback("cmd-feedback", msg, "err");
      showToast(msg, "err");
      renderDeviceDetail();
      return;
    }

    state.pendingCommandId = res.data.commandId;
    clearTimeout(state.pendingCommandTimer);
    state.pendingCommandTimer = setTimeout(() => {
      if (state.pendingCommandId === res.data.commandId) {
        setFeedback("cmd-feedback", "⚠ Thiết bị không phản hồi trong 5 giây.", "warn");
        showToast("Thiết bị không phản hồi", "warn");
        state.pendingCommandId = null;
        state.pendingCommandTarget = null;
        renderDeviceDetail();
      }
    }, 5000);
  } catch (err) {
    state.pendingCommandId = null;
    state.pendingCommandTarget = null;
    setFeedback("cmd-feedback", `Lỗi kết nối: ${err.message}`, "err");
    showToast(`Lỗi kết nối: ${err.message}`, "err");
    renderDeviceDetail();
  }
}

// --- Threshold Update (PUT /api/devices/{id}/thresholds -> 200 applied / 202 pending) ---

async function submitThresholds(event) {
  event.preventDefault();
  const dev = getSelectedDevice();
  if (!dev || !isAdmin()) return;

  const warn = parseInt(document.getElementById("input-warn").value, 10);
  const danger = parseInt(document.getElementById("input-danger").value, 10);
  const mq2Warn = parseInt(document.getElementById("input-mq2-warn").value, 10);
  const mq2Danger = parseInt(document.getElementById("input-mq2-danger").value, 10);
  const tempWarn = parseFloat(document.getElementById("input-temp-warn").value);
  const tempDanger = parseFloat(document.getElementById("input-temp-danger").value);
  const humWarn = parseFloat(document.getElementById("input-hum-warn").value);
  const humDanger = parseFloat(document.getElementById("input-hum-danger").value);

  if (!(warn > 0 && warn < danger)) {
    setFeedback("config-feedback", "Lỗi: Ngưỡng MQ-135 phải thỏa 0 < WARNING < DANGER.", "err");
    return;
  }
  if (!(mq2Warn > 0 && mq2Warn < mq2Danger)) {
    setFeedback("config-feedback", "Lỗi: Ngưỡng MQ-2 phải thỏa 0 < WARNING < DANGER.", "err");
    return;
  }
  if (!(tempWarn > 0 && tempWarn < tempDanger && tempDanger <= 100)) {
    setFeedback("config-feedback", "Lỗi: Ngưỡng Nhiệt độ phải thỏa 0 < WARNING < DANGER ≤ 100.", "err");
    return;
  }
  if (!(humWarn > 0 && humWarn < humDanger && humDanger <= 100)) {
    setFeedback("config-feedback", "Lỗi: Ngưỡng Độ ẩm phải thỏa 0 < WARNING < DANGER ≤ 100.", "err");
    return;
  }

  const saveBtn = document.getElementById("btn-save-thresholds");
  const origLabel = saveBtn.textContent;
  saveBtn.disabled = true;
  saveBtn.classList.add("btn-loading");
  saveBtn.textContent = "⏳ Đang lưu & đồng bộ...";
  setFeedback("config-feedback", "⏳ Đang gửi cấu hình ngưỡng xuống thiết bị...", "info");

  try {
    const res = await apiFetch(`/api/devices/${encodeURIComponent(dev.deviceId)}/thresholds`, {
      method: "PUT",
      body: JSON.stringify({ warn, danger, mq2Warn, mq2Danger, tempWarn, tempDanger, humWarn, humDanger }),
    });

    if (res.status === 200) {
      setFeedback("config-feedback", `✓ Đã áp dụng ngưỡng mới trên thiết bị (v${res.data.configVersion}).`, "ok");
      showToast(`Đã áp dụng ngưỡng mới (v${res.data.configVersion})`, "ok");
      dev.thresholds = {
        warn: res.data.warn,
        danger: res.data.danger,
        mq2Warn: res.data.mq2Warn,
        mq2Danger: res.data.mq2Danger,
        tempWarn: res.data.tempWarn,
        tempDanger: res.data.tempDanger,
        humWarn: res.data.humWarn,
        humDanger: res.data.humDanger,
      };
      dev.configVersion = res.data.configVersion;
      dev.configAppliedVersion = res.data.configVersion;
      dev.configStatus = "applied";
    } else if (res.status === 202) {
      setFeedback("config-feedback", `✓ Đã lưu (v${res.data.configVersion}) — Đang chờ thiết bị xác nhận.`, "warn");
      showToast(`Đã lưu ngưỡng (v${res.data.configVersion}), chờ thiết bị online`, "warn");
      dev.thresholds = {
        warn: res.data.warn,
        danger: res.data.danger,
        mq2Warn: res.data.mq2Warn,
        mq2Danger: res.data.mq2Danger,
        tempWarn: res.data.tempWarn,
        tempDanger: res.data.tempDanger,
        humWarn: res.data.humWarn,
        humDanger: res.data.humDanger,
      };
      dev.configVersion = res.data.configVersion;
      dev.configStatus = "pending";
    } else {
      const msg = `Lỗi (${res.status}): ${res.data?.detail || "Không thể cập nhật ngưỡng"}`;
      setFeedback("config-feedback", msg, "err");
      showToast(msg, "err");
    }
    renderDeviceDetail();
    syncChartThresholdLines(dev);
  } catch (err) {
    setFeedback("config-feedback", `Lỗi kết nối: ${err.message}`, "err");
    showToast(`Lỗi kết nối: ${err.message}`, "err");
  } finally {
    saveBtn.classList.remove("btn-loading");
    saveBtn.textContent = origLabel;
    saveBtn.disabled = !isAdmin();
  }
}

// --- Charts (High contrast for black-and-white printing) ---

const LIVE_WINDOWS = {
  live30: { seconds: 30, maxPoints: 20, label: "30 giây" },
  live: { seconds: 60, maxPoints: 30, label: "60 giây" },
  live120: { seconds: 120, maxPoints: 60, label: "2 phút" },
};

function getChartWindowConfig(range) {
  if (LIVE_WINDOWS[range]) {
    const cfg = LIVE_WINDOWS[range];
    return {
      isLive: true,
      windowMs: cfg.seconds * 1000,
      maxPoints: cfg.maxPoints,
      label: cfg.label,
    };
  }
  const minutes = parseInt(range, 10) || 15;
  const label =
    minutes >= 60 ? `${minutes / 60} giờ` : `${minutes} phút`;
  return {
    isLive: false,
    windowMs: minutes * 60 * 1000,
    maxPoints: null,
    label,
  };
}

function makeVerticalGradient(ctx, topColor, bottomColor) {
  return (context) => {
    const { chart } = context;
    const { chartArea } = chart;
    if (!chartArea) return topColor;
    const gradient = ctx.createLinearGradient(0, chartArea.top, 0, chartArea.bottom);
    gradient.addColorStop(0, topColor);
    gradient.addColorStop(1, bottomColor);
    return gradient;
  };
}

function sanitizeEnvValue(val) {
  if (typeof val !== "number" || Number.isNaN(val)) return null;
  // Filter occasional DHT11 cold-start 0°C / 0% glitch so auto-scale stays sharp
  if (val <= 0) return null;
  return val;
}

function initCharts() {
  if (typeof Chart === "undefined") return;
  const gasCtx = document.getElementById("gas-chart").getContext("2d");
  const envCtx = document.getElementById("env-chart").getContext("2d");
  const hdRatio = Math.max(window.devicePixelRatio || 1, 2);

  const commonLegend = {
    position: "top",
    align: "center",
    labels: {
      usePointStyle: true,
      pointStyle: "line",
      boxWidth: 18,
      boxHeight: 3,
      padding: 14,
      color: "#334155",
      font: {
        family: "Inter, -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif",
        size: 11.5,
        weight: "600",
      },
    },
  };

  const commonTooltip = {
    backgroundColor: "rgba(15, 23, 42, 0.94)",
    titleColor: "#f8fafc",
    bodyColor: "#e2e8f0",
    borderColor: "rgba(148, 163, 184, 0.28)",
    borderWidth: 1,
    padding: 10,
    cornerRadius: 8,
    displayColors: true,
    boxPadding: 5,
    titleFont: { size: 11.5, weight: "600" },
    bodyFont: { size: 11.5, weight: "500" },
  };

  const latestPointRadius = (ctx) => {
    const len = ctx.dataset.data.length;
    if (len === 0) return 0;
    return ctx.dataIndex === len - 1 ? 4 : 0;
  };

  state.gasChart = new Chart(gasCtx, {
    type: "line",
    data: {
      labels: [],
      datasets: [
        {
          label: "MQ-135 (Khí/Khói)",
          data: [],
          borderColor: "#0f172a",
          backgroundColor: makeVerticalGradient(
            gasCtx,
            "rgba(15, 23, 42, 0.16)",
            "rgba(15, 23, 42, 0.0)"
          ),
          borderWidth: 2.25,
          borderCapStyle: "round",
          borderJoinStyle: "round",
          pointRadius: latestPointRadius,
          pointBackgroundColor: "#0f172a",
          pointBorderColor: "#ffffff",
          pointBorderWidth: 1.5,
          pointHoverRadius: 5,
          pointHitRadius: 10,
          tension: 0.28,
          cubicInterpolationMode: "monotone",
          fill: true,
        },
        {
          label: "MQ-2 (Gas/Khói)",
          data: [],
          borderColor: "#dc2626",
          backgroundColor: makeVerticalGradient(
            gasCtx,
            "rgba(220, 38, 38, 0.14)",
            "rgba(220, 38, 38, 0.0)"
          ),
          borderWidth: 2.25,
          borderCapStyle: "round",
          borderJoinStyle: "round",
          pointRadius: latestPointRadius,
          pointBackgroundColor: "#dc2626",
          pointBorderColor: "#ffffff",
          pointBorderWidth: 1.5,
          pointHoverRadius: 5,
          pointHitRadius: 10,
          tension: 0.28,
          cubicInterpolationMode: "monotone",
          fill: true,
        },
        {
          label: "MQ-135 WARNING",
          data: [],
          borderColor: "#d97706",
          borderWidth: 1.4,
          borderDash: [6, 4],
          pointRadius: 0,
          pointHoverRadius: 0,
          fill: false,
        },
        {
          label: "MQ-135 DANGER",
          data: [],
          borderColor: "#b91c1c",
          borderWidth: 1.4,
          borderDash: [3, 3],
          pointRadius: 0,
          pointHoverRadius: 0,
          fill: false,
        },
      ],
    },
    options: {
      devicePixelRatio: hdRatio,
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      normalized: true,
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: commonLegend,
        tooltip: {
          ...commonTooltip,
          callbacks: {
            label: (ctx) => {
              const v = ctx.parsed.y;
              if (v === null || v === undefined) return `${ctx.dataset.label}: -`;
              return `${ctx.dataset.label}: ${Math.round(v)} ADC`;
            },
          },
        },
      },
      scales: {
        y: {
          beginAtZero: true,
          grace: "12%",
          border: { display: false },
          grid: { color: "#e2e8f0", tickLength: 0 },
          ticks: {
            padding: 8,
            font: { size: 11, weight: "500" },
            color: "#475569",
          },
        },
        x: {
          border: { color: "#cbd5e1" },
          grid: { color: "rgba(226, 232, 240, 0.45)", drawTicks: false },
          ticks: {
            maxTicksLimit: 7,
            autoSkip: true,
            autoSkipPadding: 18,
            maxRotation: 0,
            padding: 6,
            font: { size: 11, weight: "500" },
            color: "#475569",
          },
        },
      },
    },
  });

  state.envChart = new Chart(envCtx, {
    type: "line",
    data: {
      labels: [],
      datasets: [
        {
          label: "Nhiệt độ (°C)",
          data: [],
          borderColor: "#0d9488",
          backgroundColor: makeVerticalGradient(
            envCtx,
            "rgba(13, 148, 136, 0.16)",
            "rgba(13, 148, 136, 0.0)"
          ),
          borderWidth: 2.25,
          borderCapStyle: "round",
          borderJoinStyle: "round",
          pointRadius: latestPointRadius,
          pointBackgroundColor: "#0d9488",
          pointBorderColor: "#ffffff",
          pointBorderWidth: 1.5,
          pointHoverRadius: 5,
          pointHitRadius: 10,
          tension: 0.28,
          cubicInterpolationMode: "monotone",
          spanGaps: true,
          fill: true,
          yAxisID: "yTemp",
        },
        {
          label: "Độ ẩm (%)",
          data: [],
          borderColor: "#2563eb",
          backgroundColor: makeVerticalGradient(
            envCtx,
            "rgba(37, 99, 235, 0.12)",
            "rgba(37, 99, 235, 0.0)"
          ),
          borderWidth: 2.25,
          borderCapStyle: "round",
          borderJoinStyle: "round",
          pointRadius: latestPointRadius,
          pointBackgroundColor: "#2563eb",
          pointBorderColor: "#ffffff",
          pointBorderWidth: 1.5,
          pointHoverRadius: 5,
          pointHitRadius: 10,
          tension: 0.28,
          cubicInterpolationMode: "monotone",
          spanGaps: true,
          fill: true,
          yAxisID: "yHum",
        },
      ],
    },
    options: {
      devicePixelRatio: hdRatio,
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      normalized: true,
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: commonLegend,
        tooltip: {
          ...commonTooltip,
          callbacks: {
            label: (ctx) => {
              const v = ctx.parsed.y;
              if (v === null || v === undefined) return `${ctx.dataset.label}: -`;
              const unit = ctx.dataset.yAxisID === "yTemp" ? "°C" : "%";
              return `${ctx.dataset.label}: ${v.toFixed(1)} ${unit}`;
            },
          },
        },
      },
      scales: {
        x: {
          border: { color: "#cbd5e1" },
          grid: { color: "rgba(226, 232, 240, 0.45)", drawTicks: false },
          ticks: {
            maxTicksLimit: 7,
            autoSkip: true,
            autoSkipPadding: 18,
            maxRotation: 0,
            padding: 6,
            font: { size: 11, weight: "500" },
            color: "#475569",
          },
        },
        yTemp: {
          type: "linear",
          position: "left",
          beginAtZero: false,
          grace: "20%",
          border: { display: false },
          title: { display: true, text: "°C", font: { size: 11, weight: "600" }, color: "#0d9488" },
          grid: { color: "#e2e8f0", tickLength: 0 },
          ticks: {
            padding: 8,
            font: { size: 11, weight: "500" },
            color: "#0f766e",
          },
        },
        yHum: {
          type: "linear",
          position: "right",
          beginAtZero: false,
          grace: "20%",
          afterDataLimits: (scale) => {
            if (scale.min < 0) scale.min = 0;
            if (scale.max > 100) scale.max = 100;
            if (scale.max - scale.min < 8) {
              const mid = (scale.max + scale.min) / 2;
              scale.min = Math.max(0, Math.floor(mid - 4));
              scale.max = Math.min(100, Math.ceil(mid + 4));
            }
          },
          border: { display: false },
          title: { display: true, text: "%", font: { size: 11, weight: "600" }, color: "#2563eb" },
          grid: { drawOnChartArea: false },
          ticks: {
            padding: 8,
            font: { size: 11, weight: "500" },
            color: "#1d4ed8",
          },
        },
      },
    },
  });
}

function renderSparkline(svgId, rawValues, strokeColor = "#1f5c4e") {
  const svg = document.getElementById(svgId);
  if (!svg) return;
  const nums = rawValues.filter((v) => typeof v === "number" && !Number.isNaN(v)).slice(-24);
  if (nums.length < 2) {
    svg.innerHTML =
      '<line x1="2" y1="24" x2="178" y2="24" stroke="#cbd5e1" stroke-width="1.5" stroke-dasharray="4 3" />';
    return;
  }
  const min = Math.min(...nums);
  const max = Math.max(...nums);
  const span = max - min || 1;
  const w = 176;
  const h = 20;
  const pts = nums
    .map((v, idx) => {
      const x = 2 + (idx / (nums.length - 1)) * w;
      const y = 4 + h - ((v - min) / span) * h;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
  svg.innerHTML = `<polyline fill="none" stroke="${strokeColor}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" points="${pts}" />`;
}

function updateChartStatsAndSparklines() {
  if (!state.gasChart || !state.envChart) return;
  const gasVals = state.gasChart.data.datasets[0].data || [];
  const mq2Vals = state.gasChart.data.datasets[1].data || [];
  const tempVals = state.envChart.data.datasets[0].data || [];
  const humVals = state.envChart.data.datasets[1].data || [];

  renderSparkline("spark-mq135", gasVals, "#111827");
  renderSparkline("spark-mq2", mq2Vals, "#dc2626");
  renderSparkline("spark-temp", tempVals, "#1f5c4e");
  renderSparkline("spark-hum", humVals, "#2563eb");

  const avg = (arr, dec = 1) => {
    const nums = arr.filter((v) => typeof v === "number" && !Number.isNaN(v));
    if (nums.length === 0) return "-";
    return (nums.reduce((a, b) => a + b, 0) / nums.length).toFixed(dec);
  };
  const minMax = (arr, unit) => {
    const nums = arr.filter((v) => typeof v === "number" && !Number.isNaN(v));
    if (nums.length === 0) return "Min/Max: -";
    return `${Math.min(...nums).toFixed(1)}–${Math.max(...nums).toFixed(1)}${unit}`;
  };

  const elAvg135 = document.getElementById("avg-mq135");
  const elAvg2 = document.getElementById("avg-mq2");
  const elAvgTemp = document.getElementById("avg-temp");
  const elAvgHum = document.getElementById("avg-hum");
  const elCount = document.getElementById("chart-sample-count");
  const elTempMm = document.getElementById("kpi-temp-minmax");
  const elHumMm = document.getElementById("kpi-hum-minmax");

  if (elAvg135) elAvg135.textContent = avg(gasVals, 0);
  if (elAvg2) elAvg2.textContent = avg(mq2Vals, 0);
  if (elAvgTemp) elAvgTemp.textContent = tempVals.some((v) => typeof v === "number") ? `${avg(tempVals, 1)} °C` : "-";
  if (elAvgHum) elAvgHum.textContent = humVals.some((v) => typeof v === "number") ? `${avg(humVals, 1)} %` : "-";
  if (elCount) elCount.textContent = String(state.gasChart.data.datasets[0].data.length);
  if (elTempMm) elTempMm.textContent = minMax(tempVals, "°C");
  if (elHumMm) elHumMm.textContent = minMax(humVals, "%");
}

function getSelectedChartRange() {
  const el = document.getElementById("history-range-select");
  return el ? el.value : "live";
}

function updateLiveWindowIndicators(cfg) {
  const winEl = document.getElementById("chart-window-label");
  if (winEl) winEl.textContent = cfg.label;
  ["live-badge", "env-live-badge"].forEach((id) => {
    const badge = document.getElementById(id);
    if (badge) badge.classList.toggle("hidden", !cfg.isLive);
  });
}

async function loadTelemetryHistory() {
  const dev = getSelectedDevice();
  if (!dev || !state.gasChart || !state.envChart) return;

  const range = getSelectedChartRange();
  const cfg = getChartWindowConfig(range);
  updateLiveWindowIndicators(cfg);

  const now = new Date();
  const from = new Date(now.getTime() - cfg.windowMs).toISOString();
  const to = now.toISOString();

  // Always fetch raw points (bucket=0) so charts stay smooth and never clump into 1-min blocks
  const res = await apiFetch(
    `/api/devices/${encodeURIComponent(dev.deviceId)}/telemetry?from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}&bucket=0`
  );
  if (!res.ok) return;

  let rows = res.data || [];
  if (cfg.isLive && cfg.maxPoints && rows.length > cfg.maxPoints) {
    rows = rows.slice(-cfg.maxPoints);
  }

  state.chartTimestamps = rows.map((r) => new Date(r.ts).getTime());
  const labels = rows.map((r) => formatChartLabel(r.ts));

  // IMPORTANT: assign independent label arrays to each chart so push/shift never double-mutates!
  state.gasChart.data.labels = [...labels];
  state.gasChart.data.datasets[0].data = rows.map((r) => r.gas);
  state.gasChart.data.datasets[1].data = rows.map((r) => r.mq2 ?? null);
  state.gasChart.data.datasets[2].data = rows.map(() => dev.thresholds.warn);
  state.gasChart.data.datasets[3].data = rows.map(() => dev.thresholds.danger);
  state.gasChart.update("none");

  state.envChart.data.labels = [...labels];
  state.envChart.data.datasets[0].data = rows.map((r) => sanitizeEnvValue(r.temp));
  state.envChart.data.datasets[1].data = rows.map((r) => sanitizeEnvValue(r.hum));
  state.envChart.update("none");
  updateChartStatsAndSparklines();
}

function syncChartThresholdLines(dev) {
  if (!state.gasChart || !dev || state.selectedDeviceId !== dev.deviceId) return;
  const count = state.gasChart.data.labels.length;
  if (count === 0) return;
  state.gasChart.data.datasets[2].data = Array(count).fill(dev.thresholds.warn);
  state.gasChart.data.datasets[3].data = Array(count).fill(dev.thresholds.danger);
  state.gasChart.update("none");
}

function appendRealtimePoint(evt) {
  if (!state.gasChart || !state.envChart) return;
  const dev = getSelectedDevice();
  if (!dev || dev.deviceId !== evt.deviceId) return;

  const range = getSelectedChartRange();
  const cfg = getChartWindowConfig(range);
  const pointTsMs = evt.ts ? new Date(evt.ts).getTime() : Date.now();
  const label = formatChartLabel(evt.ts || new Date(pointTsMs).toISOString());

  state.chartTimestamps.push(pointTsMs);
  state.gasChart.data.labels.push(label);
  state.gasChart.data.datasets[0].data.push(evt.gas);
  state.gasChart.data.datasets[1].data.push(evt.mq2 ?? null);
  state.gasChart.data.datasets[2].data.push(dev.thresholds.warn);
  state.gasChart.data.datasets[3].data.push(dev.thresholds.danger);

  state.envChart.data.labels.push(label);
  state.envChart.data.datasets[0].data.push(sanitizeEnvValue(evt.temp));
  state.envChart.data.datasets[1].data.push(sanitizeEnvValue(evt.hum));

  // Sliding window trim: keep BOTH time window and maxPoints bounded so the timeline continuously scrolls
  const cutoff = pointTsMs - cfg.windowMs;
  while (
    state.chartTimestamps.length > 1 &&
    (state.chartTimestamps[0] < cutoff ||
      (cfg.maxPoints && state.chartTimestamps.length > cfg.maxPoints))
  ) {
    state.chartTimestamps.shift();
    state.gasChart.data.labels.shift();
    state.gasChart.data.datasets.forEach((ds) => ds.data.shift());
    state.envChart.data.labels.shift();
    state.envChart.data.datasets.forEach((ds) => ds.data.shift());
  }

  state.gasChart.update("none");
  state.envChart.update("none");
  updateChartStatsAndSparklines();
}

// --- Alerts Page ---

async function loadAlerts() {
  const onlyOpen = document.getElementById("alerts-open-only").checked;
  const res = await apiFetch(`/api/alerts?open=${onlyOpen ? "true" : "false"}`);
  if (!res.ok) return;

  const tbody = document.getElementById("alerts-tbody");
  const openAlerts = res.data.filter((a) => a.state === "open");
  const openCount = openAlerts.length;
  const dangerCount = openAlerts.filter((a) => a.level === "danger").length;
  const badge = document.getElementById("open-alert-badge");
  if (onlyOpen) {
    badge.textContent = String(openCount);
    badge.classList.toggle("hidden", openCount === 0);
  }
  const elDanger = document.getElementById("ov-alarm-danger");
  const elOpen = document.getElementById("ov-alarm-open");
  const elTotalAlarms = document.getElementById("ov-alarm-total");
  if (elDanger) elDanger.textContent = String(dangerCount);
  if (elOpen) elOpen.textContent = String(openCount);
  if (elTotalAlarms) elTotalAlarms.textContent = String(res.data.length);

  if (res.data.length === 0) {
    tbody.innerHTML = '<tr><td colspan="9">Không có cảnh báo.</td></tr>';
    return;
  }

  tbody.innerHTML = res.data
    .map((a) => {
      const ackCell = a.acknowledgedAt
        ? formatVnTime(a.acknowledgedAt)
        : '<span class="pill pill-neutral">Chưa xác nhận</span>';
      const actionBtn =
        isAdmin() && !a.acknowledgedAt
          ? `<button class="btn btn-outline ack-alert-btn" data-alert-id="${a.id}">Xác nhận</button>`
          : "-";
      const sensorLabel =
        a.sensorType === "mq2"
          ? "MQ-2 (Gas)"
          : a.sensorType === "both"
            ? "MQ-135 & MQ-2"
            : "MQ-135";
      const valuesLabel = a.mq2 != null ? `${a.gas} / ${a.mq2}` : `${a.gas} / -`;
      return `
        <tr>
          <td>#${a.id}</td>
          <td>${escapeHtml(a.deviceId)}</td>
          <td>${escapeHtml(sensorLabel)}</td>
          <td>${levelPill(a.level)}</td>
          <td>${escapeHtml(valuesLabel)}</td>
          <td>${escapeHtml(formatVnTime(a.triggeredAt))}</td>
          <td>${escapeHtml(formatVnTime(a.clearedAt))}</td>
          <td>${ackCell}</td>
          <td>${actionBtn}</td>
        </tr>
      `;
    })
    .join("");

  tbody.querySelectorAll(".ack-alert-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.alertId;
      btn.disabled = true;
      await apiFetch(`/api/alerts/${id}/ack`, { method: "POST" });
      loadAlerts();
    });
  });
}

// --- Command History Page ---

async function loadCommands() {
  const devId = document.getElementById("cmd-device-select").value || state.selectedDeviceId;
  const tbody = document.getElementById("commands-tbody");
  if (!devId) {
    tbody.innerHTML = '<tr><td colspan="7">Chưa chọn thiết bị.</td></tr>';
    return;
  }

  const res = await apiFetch(`/api/devices/${encodeURIComponent(devId)}/commands`);
  if (!res.ok) return;

  if (res.data.length === 0) {
    tbody.innerHTML = '<tr><td colspan="7">Chưa có lệnh nào.</td></tr>';
    return;
  }

  tbody.innerHTML = res.data
    .map((c) => {
      let statusClass = "pill-neutral";
      if (c.status === "acked") statusClass = "pill-ok";
      else if (c.status === "timeout" || c.status === "failed") statusClass = "pill-danger";
      else if (c.status === "sent") statusClass = "pill-warn";

      return `
        <tr>
          <td><code>${escapeHtml(c.commandId.slice(0, 8))}...</code></td>
          <td><code>${escapeHtml(JSON.stringify(c.payload))}</code></td>
          <td><span class="pill ${statusClass}">${escapeHtml(c.status)}</span></td>
          <td><code>${c.ackPayload ? escapeHtml(JSON.stringify(c.ackPayload)) : "-"}</code></td>
          <td>${escapeHtml(formatVnTime(c.createdAt))}</td>
          <td>${escapeHtml(formatVnTime(c.sentAt))}</td>
          <td>${escapeHtml(formatVnTime(c.ackedAt))}</td>
        </tr>
      `;
    })
    .join("");
}

// --- WebSocket Realtime Connection (Section 10) ---

function connectWebSocket() {
  if (!state.token) return;
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  const url = `${proto}//${window.location.host}/ws?token=${encodeURIComponent(state.token)}`;
  const indicator = document.getElementById("ws-indicator");

  const ws = new WebSocket(url);
  state.ws = ws;

  ws.onopen = () => {
    const wasReconnect = state.wsReconnectDelay > 1000;
    state.wsReconnectDelay = 1000;
    indicator.textContent = "WS: Đã kết nối";
    indicator.className = "pill pill-ok";
    // Section 10: reload full state via REST after reconnect
    if (wasReconnect) {
      refreshAll();
    }
  };

  ws.onmessage = (event) => {
    try {
      handleWsEvent(JSON.parse(event.data));
    } catch (err) {
      console.warn("Invalid WS message", err);
    }
  };

  ws.onclose = () => {
    indicator.textContent = "WS: Mất kết nối";
    indicator.className = "pill pill-danger";
    if (!state.token) return;
    clearTimeout(state.wsReconnectTimer);
    state.wsReconnectTimer = setTimeout(() => {
      state.wsReconnectDelay = Math.min(state.wsReconnectDelay * 2, 15000);
      connectWebSocket();
    }, state.wsReconnectDelay);
  };
}

function handleWsEvent(evt) {
  if (evt.type === "system") {
    renderSystemHealth(evt);
    return;
  }

  if (evt.type === "telemetry") {
    const dev = state.devices.find((d) => d.deviceId === evt.deviceId);
    if (dev) {
      dev.latest = {
        ts: evt.ts,
        gas: evt.gas,
        mq2: evt.mq2 ?? null,
        temp: evt.temp,
        hum: evt.hum,
        level: evt.level,
      };
      dev.isOnline = true;
      if (state.activeTab === "overview") {
        renderOverview();
      } else if (state.activeTab === "detail" && state.selectedDeviceId === evt.deviceId) {
        renderDeviceDetail();
        appendRealtimePoint(evt);
      }
    }
    return;
  }

  if (evt.type === "status") {
    const dev = state.devices.find((d) => d.deviceId === evt.deviceId);
    if (dev) {
      dev.isOnline = evt.isOnline;
      if (evt.mode) dev.mode = evt.mode;
      if (typeof evt.fanOn === "boolean") dev.fanOn = evt.fanOn;
      if (typeof evt.buzzerOn === "boolean") dev.buzzerOn = evt.buzzerOn;
      renderOverview();
      if (state.activeTab === "detail" && state.selectedDeviceId === evt.deviceId) {
        renderDeviceDetail();
      }
    }
    return;
  }

  if (evt.type === "command") {
    if (state.pendingCommandId && evt.commandId === state.pendingCommandId) {
      if (evt.status === "acked" || evt.status === "timeout" || evt.status === "failed") {
        clearTimeout(state.pendingCommandTimer);
        state.pendingCommandId = null;
        state.pendingCommandTarget = null;
        if (evt.status === "acked") {
          setFeedback("cmd-feedback", "✓ Thiết bị đã thực thi lệnh thành công.", "ok");
          showToast("Thực thi lệnh thành công", "ok");
        } else if (evt.status === "timeout") {
          setFeedback("cmd-feedback", "⚠ Thiết bị không phản hồi (timeout).", "warn");
          showToast("Thiết bị không phản hồi (timeout)", "warn");
        } else {
          setFeedback("cmd-feedback", "✕ Lệnh thực thi thất bại.", "err");
          showToast("Lệnh thất bại", "err");
        }
        renderDeviceDetail();
      }
    }
    if (state.activeTab === "commands") {
      loadCommands();
    }
    return;
  }

  if (evt.type === "config") {
    const dev = state.devices.find((d) => d.deviceId === evt.deviceId);
    if (dev) {
      dev.thresholds = {
        warn: evt.warn,
        danger: evt.danger,
        mq2Warn: evt.mq2Warn ?? dev.thresholds?.mq2Warn ?? 300,
        mq2Danger: evt.mq2Danger ?? dev.thresholds?.mq2Danger ?? 500,
        tempWarn: evt.tempWarn ?? dev.thresholds?.tempWarn ?? 35,
        tempDanger: evt.tempDanger ?? dev.thresholds?.tempDanger ?? 45,
        humWarn: evt.humWarn ?? dev.thresholds?.humWarn ?? 85,
        humDanger: evt.humDanger ?? dev.thresholds?.humDanger ?? 95,
      };
      if (typeof evt.configVersion === "number") {
        dev.configVersion = evt.configVersion;
      }
      dev.configAppliedVersion = evt.appliedVersion;
      dev.configStatus = evt.status;
      if (state.activeTab === "detail" && state.selectedDeviceId === evt.deviceId) {
        renderDeviceDetail();
        syncChartThresholdLines(dev);
      }
    }
    return;
  }

  if (evt.type === "alert") {
    loadAlerts();
  }
}

// --- Bootstrap ---

async function refreshAll() {
  await Promise.all([loadSystemHealth(), loadDevices(), loadAlerts()]);
  if (state.activeTab === "detail") await loadTelemetryHistory();
  if (state.activeTab === "commands") await loadCommands();
}

function enterApp() {
  document.getElementById("login-view").classList.add("hidden");
  document.getElementById("app-view").classList.remove("hidden");
  document.getElementById("user-label").textContent = state.username || "user";
  const avatarEl = document.getElementById("user-avatar");
  if (avatarEl) {
    avatarEl.textContent = (state.username || "AG").slice(0, 2).toUpperCase();
  }
  const roleSub = document.querySelector(".user-role-sub");
  if (roleSub) {
    roleSub.textContent = state.role === "admin" ? "Quản trị viên" : "Người xem (Viewer)";
  }
  document.querySelectorAll(".admin-only").forEach((el) => {
    el.classList.toggle("hidden", !isAdmin());
  });

  if (!state.gasChart) initCharts();
  refreshAll();
  connectWebSocket();
}

document.addEventListener("DOMContentLoaded", () => {
  // Login submit
  document.getElementById("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = document.getElementById("login-error");
    errEl.classList.add("hidden");

    const username = document.getElementById("login-username").value.trim();
    const password = document.getElementById("login-password").value;

    try {
      const res = await apiFetch("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ username, password }),
      });
      if (!res.ok) {
        errEl.textContent = res.data?.detail || "Sai tên đăng nhập hoặc mật khẩu";
        errEl.classList.remove("hidden");
        return;
      }
      saveSession(res.data.access_token, res.data.username, res.data.role);
      enterApp();
    } catch (err) {
      errEl.textContent = `Không kết nối được backend: ${err.message}`;
      errEl.classList.remove("hidden");
    }
  });

  document.getElementById("logout-btn").addEventListener("click", logout);

  document.querySelectorAll(".tab-btn[data-tab]").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });
  document.querySelectorAll(".quick-tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });
  const sidebarToggle = document.getElementById("sidebar-toggle-btn");
  if (sidebarToggle) {
    sidebarToggle.addEventListener("click", () => {
      document.getElementById("sidebar")?.classList.toggle("is-open");
    });
  }

  document.getElementById("refresh-overview-btn").addEventListener("click", (e) => {
    runButtonAction(e.currentTarget, "⏳ Đang tải...", "✓ Đã tải", async () => {
      await Promise.all([loadSystemHealth(), loadDevices(), loadAlerts()]);
    });
  });
  document.getElementById("refresh-alerts-btn").addEventListener("click", (e) => {
    runButtonAction(e.currentTarget, "⏳ Đang tải...", "✓ Đã tải", loadAlerts);
  });
  document.getElementById("alerts-open-only").addEventListener("change", loadAlerts);
  document.getElementById("refresh-commands-btn").addEventListener("click", (e) => {
    runButtonAction(e.currentTarget, "⏳ Đang tải...", "✓ Đã tải", loadCommands);
  });

  document.getElementById("detail-device-select").addEventListener("change", (e) => {
    state.selectedDeviceId = e.target.value;
    document.getElementById("cmd-device-select").value = e.target.value;
    renderDeviceDetail();
    loadTelemetryHistory();
  });

  document.getElementById("cmd-device-select").addEventListener("change", (e) => {
    state.selectedDeviceId = e.target.value;
    loadCommands();
  });

  document.getElementById("history-range-select").addEventListener("change", () => {
    loadTelemetryHistory();
  });

  document.getElementById("load-history-btn").addEventListener("click", (e) => {
    runButtonAction(e.currentTarget, "⏳ Đang tải...", "✓ Đã cập nhật", loadTelemetryHistory);
  });

  const delDetailBtn = document.getElementById("delete-detail-device-btn");
  if (delDetailBtn) {
    delDetailBtn.addEventListener("click", () => {
      const dev = getSelectedDevice();
      if (dev) deleteDeviceById(dev.deviceId, dev.name, delDetailBtn);
    });
  }

  // Add device (Admin)
  const addCard = document.getElementById("add-device-card");
  document.getElementById("open-add-device-btn").addEventListener("click", () => {
    addCard.classList.toggle("hidden");
  });
  document.getElementById("cancel-add-device-btn").addEventListener("click", () => {
    addCard.classList.add("hidden");
  });
  document.getElementById("add-device-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const tokenBox = document.getElementById("created-token-box");
    const res = await apiFetch("/api/devices", {
      method: "POST",
      body: JSON.stringify({
        deviceId: document.getElementById("new-device-id").value.trim(),
        name: document.getElementById("new-device-name").value.trim(),
        location: document.getElementById("new-device-location").value.trim() || null,
      }),
    });
    if (res.ok) {
      tokenBox.textContent = `Token thiết bị (chỉ hiển thị MỘT LẦN — dán vào secrets.h): ${res.data.token}`;
      tokenBox.classList.remove("hidden");
      e.target.reset();
      loadDevices();
    } else {
      tokenBox.textContent = `Lỗi (${res.status}): ${res.data?.detail || "Không tạo được thiết bị"}`;
      tokenBox.classList.remove("hidden");
    }
  });

  // Control buttons
  document.getElementById("btn-mode-auto").addEventListener("click", () => {
    sendControlCommand({ mode: "auto" }, "mode:auto");
  });
  document.getElementById("btn-mode-manual").addEventListener("click", () => {
    sendControlCommand({ mode: "manual" }, "mode:manual");
  });
  document.getElementById("btn-fan-on").addEventListener("click", () => {
    sendControlCommand({ fan: true }, "fan:on");
  });
  document.getElementById("btn-fan-off").addEventListener("click", () => {
    sendControlCommand({ fan: false }, "fan:off");
  });
  document.getElementById("btn-buzzer-on")?.addEventListener("click", () => {
    sendControlCommand({ buzzer: true }, "buzzer:on");
  });
  document.getElementById("btn-buzzer-off")?.addEventListener("click", () => {
    sendControlCommand({ buzzer: false }, "buzzer:off");
  });
  document.getElementById("btn-silence-manual")?.addEventListener("click", () => {
    sendControlCommand({ mode: "manual", fan: false, buzzer: false }, "silence");
  });

  // Thresholds form
  document.getElementById("threshold-form").addEventListener("submit", submitThresholds);

  if (state.token) {
    enterApp();
  }
});
