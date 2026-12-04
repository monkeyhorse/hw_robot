"use strict";

const element = (id) => document.getElementById(id);
const cameraImage = element("camera-image");
const mirrorImage = element("frame");
const confirmScene = element("mission-confirm");
const confirmDrive = element("drive-confirm");
const driveButtons = Array.from(element("drive").querySelectorAll("button"));
const navigationKeys = new Set([
  "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Tab", "Enter",
  "Backspace", "Delete", "Home", "End", "PageUp", "PageDown",
]);

let view = "dashboard";
let pageActive = true;
let dashboard = null;
let dashboardRequest = null;
let dashboardTimer = null;
let missionRequest = null;
let selectedPoints = [];
let pointsKey = "";
let plansKey = "";
let savingPlan = false;
let editingPlan = null;
let editorMap;
const profilePicker = element("plan-return");

function pointLabel(point) {
  return point.alias ? `${point.name} · ${point.alias}` : point.name;
}
let reportsKey = "";
let eventsKey = "";

let cameraEnabled = true;
let cameraRequest = null;
let cameraTimer = null;
let cameraSequence = null;
let cameraAt = 0;
let cameraSampleAt = 0;
let cameraSampleFrames = 0;
let cameraFps = null;

let mirrorState = null;
let mirrorRequest = null;
let mirrorTimer = null;
let mirrorSession = 0;
let displayFrame = null;
let tabsKey = "";
let lastMove = 0;
let command = Promise.resolve();
let driveTimer = null;
let drivePending = false;

function foreground() {
  return pageActive && !document.hidden;
}

function connection(message, tone) {
  const indicator = element("connection");
  if (indicator.textContent !== message) indicator.textContent = message;
  indicator.dataset.tone = tone;
}

function clearImage(image) {
  const previous = image.getAttribute("src");
  image.removeAttribute("src");
  image.hidden = true;
  if (previous) URL.revokeObjectURL(previous);
}

async function displayJpeg(image, response, signal) {
  const url = URL.createObjectURL(await response.blob());
  const next = new Image();
  next.src = url;
  try {
    await next.decode();
    if (signal.aborted) return null;
    const previous = image.getAttribute("src");
    image.src = url;
    image.hidden = false;
    if (previous) URL.revokeObjectURL(previous);
    return {width: next.naturalWidth, height: next.naturalHeight};
  } finally {
    if (image.getAttribute("src") !== url) URL.revokeObjectURL(url);
  }
}

function canCancelMission() {
  const mission = dashboard?.mission;
  return Boolean(mission?.can_cancel && mission.instance_id && missionRequest?.action !== "cancel");
}

function setMissionControls() {
  const mission = dashboard?.mission;
  const missionPending = Boolean(missionRequest);
  confirmScene.disabled = !mission?.can_start || missionPending;
  element("mission-start").disabled = !mission?.can_start || missionPending || !selectedPoints.length || !confirmScene.checked;
  element("mission-cancel").disabled = !canCancelMission();
  element("show-mirror").disabled = Boolean(mission?.active || missionPending);

  const canPlan = Boolean(dashboard?.map_id && !mission?.active && !missionPending && !savingPlan);
  const picker = element("plan-picker");
  picker.disabled = !canPlan || !picker.value;
  element("plan-load").disabled = picker.disabled;
  element("plan-save").disabled = !canPlan || !selectedPoints.length;

  element("plan-update").disabled = !canPlan || !selectedPoints.length || !editingPlan;
  element("plan-update").textContent = editingPlan ? `更新「${editingPlan.name}」` : "更新方案";
  profilePicker.disabled = !canPlan;
  const names = new Map((dashboard?.points ?? []).map((point) => [point.id, pointLabel(point)]));
  const queue = element("mission-queue");
  queue.hidden = !selectedPoints.length || mission?.active;
  queue.textContent = selectedPoints.map((id) => names.get(id)).join(" → ");
  const ranks = new Map(selectedPoints.map((id, index) => [id, index + 1]));
  for (const row of element("point-list").children) {
    const input = row.querySelector("input");
    row.querySelector("button").disabled = !canPlan;
    input.checked = ranks.has(input.value);
    input.disabled = !dashboard || Boolean(mission?.active || missionPending) || input.dataset.enabled !== "true";
    const order = ranks.has(input.value) ? `第 ${ranks.get(input.value)} 站` : "";
    const rank = row.querySelector("output");
    if (rank.textContent !== order) rank.textContent = order;
  }
}

function renderPoints(points) {
  const key = JSON.stringify(points);
  if (key === pointsKey) return;
  pointsKey = key;
  const enabled = new Set(points.filter((point) => point.enabled).map((point) => point.id));
  selectedPoints = selectedPoints.filter((id) => enabled.has(id));
  element("point-count").textContent = points.length ? `${points.length} 个` : "";
  element("points-empty").hidden = Boolean(points.length);
  element("points-empty").textContent = "当前地图没有已保存的巡检点。";
  element("point-list").replaceChildren(...points.map((point) => {
    const item = document.createElement("li");
    const label = document.createElement("label");
    label.className = "list-row";
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.value = point.id;
    checkbox.dataset.enabled = String(point.enabled);
    checkbox.addEventListener("change", () => {
      if (checkbox.checked) selectedPoints.push(point.id);
      else selectedPoints = selectedPoints.filter((id) => id !== point.id);
      setMissionControls();
    });
    const content = document.createElement("span");
    content.textContent = pointLabel(point);
    if (point.actions?.length) {
      const actions = document.createElement("small");
      actions.textContent = point.actions.join(" · ");
      content.append(actions);
    }
    label.append(checkbox, content, document.createElement("output"));
    const aliasButton = document.createElement("button");
    aliasButton.type = "button";
    aliasButton.textContent = "编辑别名";
    aliasButton.setAttribute("aria-label", point.name + " 编辑别名");
    aliasButton.addEventListener("click", () => editPointAlias(point));
    item.append(label, aliasButton);
    return item;
  }));
}

function renderPlans() {
  const names = Object.keys(dashboard.plans);
  const key = JSON.stringify([dashboard.map_id, names]);
  if (plansKey === key) return;
  plansKey = key;
  const picker = element("plan-picker");
  const previous = picker.value;
  picker.replaceChildren(...(names.length ? names.map(name => new Option(name, name))
                                         : [new Option("暂无已保存方案", "")]));
  if (names.includes(previous)) picker.value = previous;
}

element("plan-load").addEventListener("click", () => {
  const name = element("plan-picker").value;
  const ids = dashboard?.plans[name];
  if (!Array.isArray(ids)) return;
  const notice = element("plan-notice");
  if (ids.length > 32) {
    notice.textContent = "网页单次最多启动 32 站，请在车机载入此方案。";
    return;
  }
  const enabled = new Set(dashboard.points.filter(p => p.enabled).map(p => p.id));
  const missing = ids.flatMap((id, i) => enabled.has(id) ? [] : [i + 1]);
  const queue = ids.filter(id => enabled.has(id));
  if (missing.length && !window.confirm(`第 ${missing.join("、")} 站已失效。载入其余 ${queue.length} 站以编辑方案？`)) return;
  selectedPoints = queue;
  profilePicker.value = dashboard.plan_returns[name] ?? "direct";
  editingPlan = {name, previous: {point_ids: ids.slice(), return_profile: profilePicker.value}};
  confirmScene.checked = false;
  setMissionControls();
  notice.textContent = `已载入「${name}」 · ${queue.length} 站。` + (missing.length ? "请补选点位后更新。" : "");
});

profilePicker.addEventListener("change", () => {
  confirmScene.checked = false;
  setMissionControls();
});

async function postEdit(body) {
  const response = await fetch("/api/dashboard/action", {
    method: "POST",
    headers: {"Content-Type": "application/json", "X-Homeguard-Token": dashboard.token},
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(5000),
  });
  const result = await response.json();
  if (!response.ok || !result.ok) throw new Error(result.error || "保存失败");
}

async function editPointAlias(point) {
  const alias = window.prompt(point.name + " 的别名（留空可清除）", point.alias || "");
  if (alias === null) return;
  const notice = element("plan-notice");
  try {
    await postEdit({action: "set_point_alias", point_id: point.id, map_id: dashboard.map_id,
                    previous: point.alias || "", alias: alias.trim()});
    notice.textContent = `${point.name} 的别名已保存。`;
    stopDashboardPoll();
    await pollDashboard();
  } catch (error) {
    notice.textContent = error.message;
  }
}

element("plan-save").addEventListener("click", () => {
  let number = 1;
  while (Object.hasOwn(dashboard.plans, String(number))) number++;
  const name = window.prompt("保存新方案 · 方案名称", String(number))?.trim();
  if (name) writePlan(name, null);
});
element("plan-update").addEventListener("click", () => {
  if (editingPlan) writePlan(editingPlan.name, editingPlan.previous);
});

async function writePlan(name, previous) {
  const notice = element("plan-notice");
  const body = {action: "save_plan", name, map_id: dashboard.map_id, point_ids: selectedPoints.slice(),
                return_profile: profilePicker.value, previous};
  savingPlan = true;
  setMissionControls();
  try {
    await postEdit(body);
    editingPlan = {name, previous: {point_ids: body.point_ids, return_profile: body.return_profile}};
    notice.textContent = `已保存方案「${name}」。`;
    stopDashboardPoll();
    await pollDashboard();
    if (dashboard?.map_id === body.map_id && Object.hasOwn(dashboard.plans, name)) element("plan-picker").value = name;
  } catch (error) {
    notice.textContent = error.message;
  } finally {
    savingPlan = false;
    setMissionControls();
  }
}

function renderReports(reports) {
  const key = JSON.stringify(reports);
  if (key === reportsKey) return;
  reportsKey = key;
  element("reports-empty").hidden = Boolean(reports.length);
  element("reports-empty").textContent = "暂无巡检报告。";
  element("report-list").replaceChildren(...reports.map((report) => {
    const item = document.createElement("li");
    const url = new URL(report.url, location.href);
    if (url.origin !== location.origin) return item;
    const link = document.createElement("a");
    link.className = "list-row report-link";
    link.href = url.href;
    link.target = "_blank";
    link.rel = "noopener";
    const title = document.createElement("span");
    title.textContent = report.title;
    link.append(title);
    if (report.created_at) {
      const date = document.createElement("time");
      date.textContent = report.created_at;
      link.append(date);
    }
    item.append(link);
    return item;
  }));
}

function renderDashboard() {
  const {mission, points, reports} = dashboard;
  if (editorMap !== dashboard.map_id) {
    editingPlan = null;
    selectedPoints = [];
    profilePicker.value = "direct";
    element("plan-notice").textContent = "";
    confirmScene.checked = false;
    editorMap = dashboard.map_id;
  }
  const badge = element("mission-status");
  const label = mission.active ? "执行中" : "空闲";
  if (badge.textContent !== label) badge.textContent = label;
  badge.dataset.tone = mission.active ? "ready" : "idle";
  element("mission-message").textContent = mission.message || (mission.active ? "正在执行现场巡检。" : "选择巡检点后，按所选顺序执行。");
  const request = missionRequest;
  if (request && (request.token !== dashboard.token ||
      (request.action === "start" ? mission.active : mission.instance_id !== request.instanceId))) {
    missionRequest = null;
    request.controller.abort();
    element("mission-notice").textContent = "";
  }
  const newestEvents = mission.events.slice(-12);
  const key = JSON.stringify(newestEvents);
  if (key !== eventsKey) {
    eventsKey = key;
    const list = element("mission-events");
    list.replaceChildren(...newestEvents.map((event) => {
      const item = document.createElement("li");
      item.textContent = event;
      return item;
    }));
    list.scrollTop = list.scrollHeight;
  }
  renderPoints(points);
  renderPlans();
  renderReports(reports);
  if (mission.active) {
    confirmScene.checked = false;
    if (view === "mirror") selectView("dashboard");
  }
  setMissionControls();
}

function stopDashboardPoll() {
  window.clearTimeout(dashboardTimer);
  dashboardRequest?.abort();
  dashboardRequest = null;
}

async function pollDashboard() {
  if (!foreground() || dashboardRequest) return;
  const request = new AbortController();
  dashboardRequest = request;
  const timeout = window.setTimeout(() => request.abort("timeout"), 3500);
  try {
    const response = await fetch("/api/dashboard", {cache: "no-store", signal: request.signal});
    if (!response.ok) throw new Error("无法读取巡检状态");
    const state = await response.json();
    if (request.signal.aborted) return;
    dashboard = {
      token: state.token,
      map_id: state.map_id,
      plans: state.plans ?? {},
      plan_returns: state.plan_returns ?? {},
      mission: {events: [], ...state.mission},
      points: state.points ?? [],
      reports: state.reports ?? [],
    };
    renderDashboard();
    if (view === "dashboard") connection("车机在线", "ready");
  } catch (_) {
    if (dashboardRequest !== request) return;
    dashboard = null;
    const badge = element("mission-status");
    badge.textContent = "状态不可用";
    badge.dataset.tone = "error";
    setMissionControls();
    if (view === "dashboard") connection("车机连接中断", "error");
  } finally {
    window.clearTimeout(timeout);
    if (dashboardRequest === request) {
      dashboardRequest = null;
      if (foreground()) dashboardTimer = window.setTimeout(pollDashboard, 800);
    }
  }
}

async function missionAction(action) {
  if (!dashboard) return;
  const start = action === "start";
  if (start ? (missionRequest || !dashboard.mission.can_start || !selectedPoints.length || !confirmScene.checked)
            : !canCancelMission()) return;
  const prior = missionRequest;
  const request = {
    action, token: dashboard.token, instanceId: dashboard.mission.instance_id,
    controller: new AbortController(),
  };
  missionRequest = request;
  prior?.controller.abort();
  const notice = element("mission-notice");
  if (start) confirmScene.checked = false;
  setMissionControls();
  notice.textContent = start ? "正在请求启动巡检…" : "正在请求取消巡检…";
  const timeout = window.setTimeout(() => request.controller.abort(), 5000);
  let response;
  let waitForExit = false;
  try {
    const body = start ? {action, point_ids: selectedPoints, confirmed: true, map_id: dashboard.map_id, return_profile: profilePicker.value}
                       : {action, instance_id: request.instanceId};
    response = await fetch("/api/dashboard/action", {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-Homeguard-Token": request.token},
      body: JSON.stringify(body),
      signal: request.controller.signal,
    });
    const result = await response.json().catch(() => ({}));
    if (missionRequest !== request) return;
    if (!response.ok || !result.ok) throw new Error(result.error || "车机未接受请求，请核对现场状态后重试。");
    waitForExit = !start;
    notice.textContent = start ? "车机已接受启动请求。" : "车机已接受取消请求，正在等待任务退出。";
  } catch (error) {
    if (missionRequest !== request) return;
    if (request.controller.signal.aborted || !response) {
      notice.textContent = start ? "未收到启动回执，请查看车机任务状态。"
                                 : "未收到取消回执，请查看车机任务状态。";
    } else {
      notice.textContent = error.message;
    }
  } finally {
    window.clearTimeout(timeout);
  }
  if (missionRequest === request) {
    stopDashboardPoll();
    await pollDashboard();
    if (missionRequest === request && !waitForExit) {
      missionRequest = null;
      setMissionControls();
    }
  }
}

function cameraActive() {
  return foreground() && view === "dashboard" && cameraEnabled;
}

function waitForCamera(message) {
  clearImage(cameraImage);
  element("camera-meta").textContent = "";
  const waiting = element("camera-waiting");
  waiting.hidden = false;
  waiting.textContent = message;
}

function stopCameraPoll() {
  window.clearTimeout(cameraTimer);
  cameraRequest?.abort();
  cameraRequest = null;
  cameraSequence = null;
  cameraAt = 0;
  cameraSampleAt = 0;
  cameraSampleFrames = 0;
  cameraFps = null;
  waitForCamera(cameraEnabled ? "等待车机相机" : "视频已暂停");
}

async function pollCamera() {
  if (!cameraActive() || cameraRequest) return;
  const request = new AbortController();
  cameraRequest = request;
  const started = performance.now();
  const timeout = window.setTimeout(() => request.abort("timeout"), 2200);
  try {
    const url = cameraSequence === null ? "/api/camera" : `/api/camera?after=${cameraSequence}`;
    const response = await fetch(url, {cache: "no-store", signal: request.signal});
    if (response.status === 204) {
      if (cameraAt && performance.now() - cameraAt > 1800) {
        waitForCamera("等待新的相机画面");
        cameraSequence = null;
        cameraAt = 0;
        cameraSampleAt = 0;
        cameraSampleFrames = 0;
        cameraFps = null;
      }
      return;
    }
    if (!response.ok) throw new Error("相机预览暂不可用");
    const header = response.headers.get("X-Homeguard-Frame");
    const sequence = Number(header);
    if (header === null || !Number.isSafeInteger(sequence) || sequence < 0) throw new Error("无效的相机画面序号");
    const size = await displayJpeg(cameraImage, response, request.signal);
    if (!size) return;
    cameraAt = performance.now();
    cameraSequence = sequence;
    if (!cameraSampleAt) cameraSampleAt = cameraAt;
    else cameraSampleFrames += 1;
    const elapsed = cameraAt - cameraSampleAt;
    if (elapsed >= 1200) {
      cameraFps = Math.round(cameraSampleFrames * 1000 / elapsed);
      cameraSampleAt = cameraAt;
      cameraSampleFrames = 0;
    }
    const rate = cameraFps === null ? "" : ` · 网页 ${cameraFps} FPS`;
    element("camera-meta").textContent = `${size.width} × ${size.height}${rate}${dashboard?.vision ? " · " + dashboard.vision : ""}`;
    element("camera-waiting").hidden = true;
  } catch (_) {
    if (cameraRequest === request) waitForCamera("相机预览暂不可用，正在重试");
  } finally {
    window.clearTimeout(timeout);
    if (cameraRequest === request) {
      cameraRequest = null;
      if (cameraActive()) cameraTimer = window.setTimeout(pollCamera, Math.max(0, 1000 / 15 - (performance.now() - started)));
    }
  }
}

function showMirrorNotice(message) {
  element("notice").textContent = message;
}

function sendMirror(data) {
  const token = mirrorState?.token;
  const session = mirrorSession;
  if (!token || view !== "mirror" || dashboard?.mission.active) return;
  command = command.then(async () => {
    if (!foreground() || session !== mirrorSession || dashboard?.mission.active) return;
    const result = await fetch("/api/action", {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-Homeguard-Token": token},
      body: JSON.stringify(data),
    });
    if (result.status !== 202) throw new Error("操作未送达，请确认画面后重试");
    showMirrorNotice("");
  }).catch((error) => showMirrorNotice(error.message));
}

function renderMirror(next) {
  const key = JSON.stringify([next.tabs, next.current, next.mapping_view]);
  if (key !== tabsKey) {
    tabsKey = key;
    element("tabs").replaceChildren(...next.tabs.map((tab, index) => {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = tab.title;
      button.disabled = !tab.enabled;
      if (!next.mapping_view && index === next.current) button.setAttribute("aria-current", "page");
      button.addEventListener("click", () => sendMirror({kind: "tab", index, frame: mirrorState.frame}));
      return button;
    }));
  }
  const currentName = next.mapping_view ? "现场建图 RViz" : next.tabs[next.current]?.title;
  element("view-name").textContent = currentName ? `${currentName} · 低帧率` : "低帧率远程操作";
  element("mapping").hidden = !next.mapping;
  element("mapping").textContent = next.mapping_view ? "返回控制台" : "查看建图 RViz";
  element("wake").hidden = next.available;
  element("drive").hidden = !next.mapping_drive;
  if (!next.mapping_drive) {
    stopDrive();
    confirmDrive.checked = false;
  }
  updateDriveButtons();
  connection(next.available ? "车机在线 · 窗口镜像" : "车机在线 · 等待窗口", next.available ? "ready" : "waiting");
}

function mirrorActive() {
  return foreground() && view === "mirror" && !dashboard?.mission.active;
}

function stopMirrorPoll() {
  mirrorSession += 1;
  stopDrive();
  confirmDrive.checked = false;
  window.clearTimeout(mirrorTimer);
  mirrorRequest?.abort();
  mirrorRequest = null;
  mirrorState = null;
  displayFrame = null;
  clearImage(mirrorImage);
  element("waiting").textContent = "等待板端画面";
  element("waiting").hidden = false;
  element("drive").hidden = true;
  element("tabs").replaceChildren();
  tabsKey = "";
  updateDriveButtons();
}

async function pollMirror() {
  if (!mirrorActive() || mirrorRequest) return;
  const request = new AbortController();
  mirrorRequest = request;
  const timeout = window.setTimeout(() => request.abort("timeout"), 3500);
  try {
    const status = await fetch("/api/state", {cache: "no-store", signal: request.signal});
    if (!status.ok) throw new Error("无法读取板端窗口状态");
    const state = await status.json();
    if (request.signal.aborted) return;
    mirrorState = state;
    renderMirror(state);
    const response = await fetch("/api/frame", {cache: "no-store", signal: request.signal});
    if (response.status === 204) return;
    if (!response.ok) throw new Error("板端画面暂不可用");
    const size = await displayJpeg(mirrorImage, response, request.signal);
    if (size) {
      displayFrame = Number(response.headers.get("X-Homeguard-Frame"));
      element("waiting").hidden = true;
    }
  } catch (_) {
    if (mirrorRequest !== request) return;
    stopDrive();
    mirrorState = null;
    displayFrame = null;
    confirmDrive.checked = false;
    updateDriveButtons();
    clearImage(mirrorImage);
    connection("镜像连接中断", "error");
    element("waiting").textContent = "正在重新连接板端窗口";
    element("waiting").hidden = false;
  } finally {
    window.clearTimeout(timeout);
    if (mirrorRequest === request) {
      mirrorRequest = null;
      if (mirrorActive()) mirrorTimer = window.setTimeout(pollMirror, 460);
    }
  }
}

function selectView(next) {
  if (next === view || (next === "mirror" && (dashboard?.mission.active || missionRequest))) return;
  stopCameraPoll();
  stopMirrorPoll();
  const mirror = next === "mirror";
  view = next;
  element("dashboard").hidden = mirror;
  element("mirror").hidden = !mirror;
  element("show-dashboard").removeAttribute("aria-current");
  element("show-mirror").removeAttribute("aria-current");
  element(mirror ? "show-mirror" : "show-dashboard").setAttribute("aria-current", "page");
  if (mirror) {
    confirmScene.checked = false;
    setMissionControls();
    connection("正在连接板端窗口", "waiting");
    pollMirror();
  } else {
    connection(dashboard ? "车机在线" : "正在连接车机", dashboard ? "ready" : "waiting");
    pollCamera();
  }
}

function pointer(event, kind, delta) {
  if (displayFrame === null) return;
  const bounds = mirrorImage.getBoundingClientRect();
  const scale = (value, size) => Math.max(0, Math.min(10000, Math.round(10000 * value / size)));
  sendMirror({kind, frame: displayFrame, x: scale(event.clientX - bounds.left, bounds.width),
    y: scale(event.clientY - bounds.top, bounds.height), button: Math.max(0, Math.min(2, event.button)),
    buttons: event.buttons & 7, modifiers: (event.shiftKey ? 1 : 0) | (event.ctrlKey ? 2 : 0), delta});
}

function updateDriveButtons() {
  for (const button of driveButtons) button.disabled = !mirrorState?.mapping_drive || !confirmDrive.checked;
}

async function drive(direction, token = mirrorState?.token) {
  const stop = direction === "stop";
  if (!token || (!stop && (drivePending || !mirrorActive() || !confirmDrive.checked))) return;
  if (!stop) drivePending = true;
  try {
    const response = await fetch("/api/action", {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-Homeguard-Token": token},
      body: JSON.stringify({kind: "drive", direction}),
      keepalive: stop,
    });
    if (!response.ok && !stop) stopDrive();
  } catch (_) {
    if (!stop) stopDrive();
  } finally {
    if (!stop) {
      drivePending = false;
      if (driveTimer === null) drive("stop", token);
    }
  }
}

function stopDrive() {
  if (driveTimer === null) return;
  window.clearInterval(driveTimer);
  driveTimer = null;
  drive("stop");
}

function pausePage() {
  stopDrive();
  stopCameraPoll();
  stopMirrorPoll();
  stopDashboardPoll();
}

function resumePage() {
  pollDashboard();
  if (view === "dashboard") pollCamera();
  else pollMirror();
}

element("show-dashboard").addEventListener("click", () => selectView("dashboard"));
element("show-mirror").addEventListener("click", () => selectView("mirror"));
element("camera-toggle").addEventListener("click", ({currentTarget}) => {
  cameraEnabled = !cameraEnabled;
  currentTarget.textContent = cameraEnabled ? "暂停视频" : "播放视频";
  if (cameraEnabled) {
    waitForCamera("等待车机相机");
    pollCamera();
  } else stopCameraPoll();
});
element("mission-form").addEventListener("submit", (event) => {
  event.preventDefault();
  missionAction("start");
});
element("mission-cancel").addEventListener("click", () => missionAction("cancel"));
confirmScene.addEventListener("change", setMissionControls);

mirrorImage.addEventListener("contextmenu", (event) => event.preventDefault());
mirrorImage.addEventListener("pointerdown", (event) => {
  event.preventDefault();
  mirrorImage.focus({preventScroll: true});
  mirrorImage.setPointerCapture(event.pointerId);
  pointer(event, "down");
});
mirrorImage.addEventListener("pointerup", (event) => pointer(event, "up"));
mirrorImage.addEventListener("pointercancel", (event) => pointer(event, "up"));
mirrorImage.addEventListener("dblclick", (event) => pointer(event, "double"));
mirrorImage.addEventListener("pointermove", (event) => {
  const rviz = mirrorState?.tabs?.[mirrorState.current]?.title.includes("RViz");
  if ((event.buttons || mirrorState?.mapping_view || rviz) && performance.now() - lastMove >= 55) {
    lastMove = performance.now();
    pointer(event, "move");
  }
});
mirrorImage.addEventListener("wheel", (event) => {
  event.preventDefault();
  pointer(event, "wheel", event.deltaY < 0 ? 120 : -120);
}, {passive: false});
mirrorImage.addEventListener("keydown", (event) => {
  if (displayFrame === null || event.metaKey || event.ctrlKey || event.altKey) return;
  if (navigationKeys.has(event.key)) {
    event.preventDefault();
    sendMirror({kind: "key", key: event.key, frame: displayFrame, modifiers: event.shiftKey ? 1 : 0});
  } else if (Array.from(event.key).length === 1) {
    event.preventDefault();
    sendMirror({kind: "text", value: event.key, frame: displayFrame});
  }
});
element("typing").addEventListener("submit", (event) => {
  event.preventDefault();
  const field = element("text-entry");
  if (displayFrame !== null && field.value) {
    sendMirror({kind: "text", value: field.value, frame: displayFrame});
    field.value = "";
  }
});
element("mapping").addEventListener("click", () => sendMirror({kind: mirrorState?.mapping_view ? "console" : "mapping"}));
element("wake").addEventListener("click", () => sendMirror({kind: "wake"}));
element("expand").addEventListener("click", async () => {
  try {
    await element("screen").requestFullscreen();
  } catch (_) {
    showMirrorNotice("当前浏览器无法进入全屏");
  }
});
confirmDrive.addEventListener("change", () => { stopDrive(); updateDriveButtons(); });
for (const button of driveButtons) {
  button.addEventListener("pointerdown", (event) => {
    if (button.disabled) return;
    event.preventDefault();
    stopDrive();
    button.setPointerCapture(event.pointerId);
    driveTimer = window.setInterval(() => drive(button.dataset.direction), 95);
    drive(button.dataset.direction);
  });
  for (const event of ["pointerup", "pointercancel", "lostpointercapture"]) button.addEventListener(event, stopDrive);
}

window.addEventListener("blur", stopDrive);
document.addEventListener("visibilitychange", () => {
  if (foreground()) resumePage();
  else pausePage();
});
window.addEventListener("pagehide", () => { pageActive = false; pausePage(); });
window.addEventListener("pageshow", (event) => {
  if (event.persisted) { pageActive = true; resumePage(); }
});
resumePage();
