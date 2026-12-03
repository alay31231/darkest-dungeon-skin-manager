"use strict";

const motionPreview = (() => {
  const get = id => document.getElementById(id);
  const panel = get("motionPanel");
  const video = get("motionVideo");
  const slot = get("motionSlot");
  const action = get("motionAction");
  const status = get("motionStatus");
  const retry = get("motionRetry");
  const external = get("motionExternal");
  const inspector = panel.closest(".skin-inspector");
  const headers = {"X-Skin-Manager-Token": new URLSearchParams(location.search).get("token") || ""};
  const clips = new Map();
  let selected = null;
  let generation = 0;
  let resume = languageView;
  let workerRunning = false;
  let needsOptions = true;
  let activeUrl = "";

  let dock = inspector;
  const zoom = get("motionZoom");
  const dialog = get("motionDialog");

  function movePlayer(destination) {
    const playing = video.currentSrc && !video.paused;
    destination.append(panel);
    if (playing) video.play().catch(() => {});
  }

  function restorePlayer() {
    if (panel.parentElement !== dialog) return;
    movePlayer(dock);
    zoom.textContent = uiText("⤢ 放大动画");
    zoom.focus({preventScroll:true});
  }

  zoom.addEventListener("click", () => {
    if (dialog.open) {
      dialog.close();
      return;
    }
    movePlayer(dialog);
    zoom.textContent = uiText("↙ 收起动画");
    dialog.showModal();
    zoom.focus();
  });
  dialog.addEventListener("close", restorePlayer);
  for (const viewer of [dialog, get("portraitDialog")]) {
    viewer.addEventListener("click", event => {
      if (event.target !== viewer) return;
      const box = viewer.getBoundingClientRect();
      if (event.clientX < box.left || event.clientX > box.right ||
          event.clientY < box.top || event.clientY > box.bottom) viewer.close();
    });
  }

  function stop() {
    video.pause();
    video.removeAttribute("src");
    video.load();
    video.hidden = true;
    if (activeUrl) URL.revokeObjectURL(activeUrl);
    activeUrl = "";
  }

  async function request(params) {
    const response = await fetch("/api/inline-motion?" + params, {headers, cache:"no-store"});
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      const failure = new Error(displayMessage(error.error) || uiText("读取动画失败。"));
      failure.tryNext = error.try_next === true;
      throw failure;
    }
    return response;
  }

  // Keep just the latest requested selection when the user browses faster than encoding.
  async function renderLatest() {
    if (workerRunning) return;
    workerRunning = true;
    let current;
    try {
      do {
        current = generation;
        if (!selected) break;
        const query = new URLSearchParams({pack_id:selected.id, slot:slot.value});
        try {
          const chooseDefault = needsOptions;
          if (needsOptions) {
            const old = action.value;
            const names = await (await request(query)).json();
            if (current !== generation) continue;
            action.replaceChildren(...names.map(name => new Option(actionLabel(name), name)));
            const preferred = resume?.selectedPack === selected.id ? resume.motionAction : old;
            if (names.includes(preferred)) action.value = preferred;
            resume = null;
            action.disabled = !names.length;
            if (!names.length) throw new Error(uiText("这一槽位没有可预览的动作。"));
            needsOptions = false;
          }
          const first = action.value;
          const candidates = [first];
          if (chooseDefault) {
            for (const option of action.options) {
              if (option.value !== first && !option.value.startsWith("特效-")) candidates.push(option.value);
            }
          }
          let blob;
          let firstFailure;
          for (const candidate of candidates) {
            if (current !== generation) break;
            action.value = candidate;
            query.set("action", candidate);
            const key = query.toString();
            blob = clips.get(key);
            if (blob) break;
            try {
              blob = await (await request(query)).blob();
              if (current !== generation) break;
              if (clips.size >= 6) clips.delete(clips.keys().next().value);
              clips.set(key, blob);
              break;
            } catch (error) {
              if (!error.tryNext || !chooseDefault) throw error;
              firstFailure ||= error;
              status.textContent = uiTemplate`正在查找可播放动作…`;
            }
          }
          if (current !== generation) continue;
          if (!blob) throw firstFailure || new Error(uiText("没有找到能播放的人物动作。"));
          activeUrl = URL.createObjectURL(blob);
          video.src = activeUrl;
          video.hidden = false;
          status.textContent = "";
          video.muted = true;
          try { await video.play(); }
          catch (error) {
            if (current === generation && error.name !== "NotAllowedError") throw error;
          }
        } catch (error) {
          if (current !== generation) continue;
          stop();
          status.textContent = error.message || uiText("这个动作暂时无法播放。");
          retry.hidden = false;
        }
      } while (current !== generation);
    } finally { workerRunning = false; }
  }

  function refresh(options) {
    generation++;
    needsOptions = options || needsOptions;
    stop();
    retry.hidden = true;
    status.textContent = uiText("正在准备动作…");
    if (needsOptions) action.disabled = true;
    renderLatest();
  }

  external.addEventListener("click", () => { if (selected) openStandaloneMotion(selected.id, slot.value); });
  slot.addEventListener("change", () => refresh(true));
  action.addEventListener("change", () => refresh(false));
  retry.addEventListener("click", () => { clips.clear(); refresh(true); });
  return {
    select(pack, container = inspector) {
      const next = pack?.motion_slots?.length ? pack : null;
      if (selected?.id === next?.id && dock === container) return;
      if (dialog.open) {
        dialog.close();
        restorePlayer();
      }
      selected = next;
      if (dock !== container) {
        dock = container;
        dock.append(panel);
      }
      generation++;
      stop();
      panel.hidden = !next;
      inspector.classList.toggle("has-motion", Boolean(next) && dock === inspector);
      clips.clear();
      if (!next) return;
      external.hidden = !next.animation_slots?.length;
      get("motionTitle").textContent = next.title;
      slot.replaceChildren(...next.motion_slots.map(name => new Option(name, name)));
      if (resume?.selectedPack === next.id && next.motion_slots.includes(resume.motionSlot)) slot.value = resume.motionSlot;
      action.replaceChildren();
      refresh(true);
    },
  };
})();
