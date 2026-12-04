"use strict";

const query = new URLSearchParams(window.location.search);
const token = query.get("token") || "";

const elements = Object.fromEntries([
  "presetsPage", "toolsPage", "sectionTitle", "presetsPageBtn", "toolsPageBtn", "connectionState", "importSkinBtn", "manageLibraryBtn", "rescanBtn", "buildBtn", "openOutputBtn", "quitBtn",
  "deploymentChanges", "recoverDeploymentBtn",
  "showDuplicatesToggle", "duplicateCount",
  "playModeTitle", "playModeHint", "modHeroPreset", "saveModHeroPresetBtn", "modHeroesToggle",
  "browseHeroesBtn", "heroGallery", "heroGalleryGrid", "galleryFilters", "galleryCount",
  "browseContentBtn", "contentBrowser", "contentBrowserGrid", "contentBrowserCount", "contentCategoryFilters", "contentFilter", "contentSelectionCount", "backToContentBtn",
  "contentBrowserNote",
  "contentImpact", "contentSummary", "contentTags", "contentSelectionNote", "contentRelatedHeroes",
  "errorBanner", "errorBannerText", "dismissErrorBtn", "heroSearch", "clearSearchBtn",
  "heroList", "heroCount", "emptyState", "heroWorkspace", "heroAvatar", "heroName",
  "heroMeta", "lastBuildName", "choiceLabel", "selectionStrip", "selectionName", "deactivateBtn",
  "packCount", "packHint", "packList", "statusText", "outputPath", "loadingOverlay",
  "contentWorkspace", "contentAvatar", "contentCategoryKicker", "contentName", "contentMeta",
  "contentVariantBadge", "contentToggleRow", "contentToggleLabel", "contentToggleTitle", "contentToggleHint", "contentToggleControl",
  "contentActiveBadge", "contentPreview", "contentEnabledToggle", "contentCategory",
  "contentFileCount", "contentSize", "contentRoots", "contentItems", "contentPath",
  "renameContentBtn", "removeContentBtn",
  "loadingText", "loadingDetail", "modalBackdrop", "closeModalBtn", "cancelBuildBtn",
  "confirmBuildBtn", "summaryHeroCount", "summaryContentCount", "summaryBaseMods", "summaryBaseWarning", "summaryOutput", "importResultBackdrop", "importResultTitle",
  "closeImportResultBtn", "closeImportResultActionBtn", "importResultSourceName", "importResultMessage",
  "importResultHeroes", "importResultHeroCount", "importResultSkinCount", "importResultPackCount",
  "importResultPath", "jumpImportHeroBtn", "libraryBackdrop", "closeLibraryBtn",
  "closeLibraryActionBtn", "libraryHeroContext", "libraryFilterBtn", "libraryPath", "libraryList", "batchImportResultBackdrop",
  "closeBatchImportResultBtn", "closeBatchImportResultActionBtn", "batchImportResultMessage",
  "batchImportSuccessCount", "batchImportFailureCount", "batchImportTotalCount", "batchImportResultList",
  "batchImportManageLibraryBtn", "toastRegion"
].map((id) => [id, document.getElementById(id)]));

let appState = null;
let selectedHero = "";
let selectedPack = "";
let selectedContent = "";
let modHeroesExpanded = false;
const expandedContentCategories = new Set(["monster"]);
let importResultHero = "";
let libraryShowAllSources = false;
let busy = false;
let deploymentPlanId = "";
let utilityPage = "";
let showGallery = true;
let galleryFilter = "all";
let showContentBrowser = false;
let contentCategoryFilter = "all";

function contentImpactLabel(source) {
  return source.needs_adaptation ? uiText("待适配") : source.has_gameplay === true ? uiText("玩法内容")
    : source.has_gameplay === false && source.category !== "other" ? uiText("外观与配套资源") : uiText("用途待确认");
}

function contentTagsMarkup(source) {
  return (source.content_tags || []).map((tag) => `<span class="info-chip">${escapeHtml(tag)}</span>`).join("");
}

function renderContentBrowser() {
  const all = contentSources();
  elements.contentBrowserNote.textContent = all.some((source) => typeof source.has_gameplay !== "boolean")
    ? uiText("当前服务仍在使用旧分类，请退出管理器，从启动器重新打开并重新扫描，以显示新的用途标签。")
    : uiText("“Mod角色”开关只控制新增职业。这里的饰品、怪癖、敌人等内容分别勾选，保存后请比对并应用。");
  const matching = filteredContentSources().filter((source) => {
    const filter = elements.contentFilter.value || "all";
    return filter === "all" || (filter === "selected" && source.selected)
      || (filter === "gameplay" && source.has_gameplay === true)
      || (filter === "appearance" && source.has_gameplay === false && source.category !== "other" && !source.needs_adaptation)
      || (filter === "adaptation" && source.needs_adaptation);
  });
  const categories = [{ id: "all", label: uiText("全部"), icon: "" }, ...CONTENT_CATEGORIES];
  elements.contentCategoryFilters.innerHTML = categories.map((category) => {
    const count = category.id === "all" ? matching.length : matching.filter((s) => contentCategoryInfo(s).id === category.id).length;
    if (category.id !== "all" && !count && category.id !== contentCategoryFilter) return "";
    return `<button type="button" data-content-category="${escapeHtml(category.id)}" aria-pressed="${category.id === contentCategoryFilter}">${escapeHtml(category.label)} <span>${count}</span></button>`;
  }).join("");
  const sources = orderedContentSources(matching.filter((source) => contentCategoryFilter === "all" || contentCategoryInfo(source).id === contentCategoryFilter));
  elements.contentBrowserCount.textContent = String(sources.length);
  elements.contentSelectionCount.textContent = uiTemplate`全部内容已选 ${all.filter((s) => s.selected).length} / ${all.length}`;
  elements.contentBrowserGrid.innerHTML = sources.length ? sources.map((source) => {
    const category = contentCategoryInfo(source);
    const variant = contentVariantInfo(source);
    const blocked = source.needs_adaptation && !source.selected;
    return `<article class="content-card${source.selected ? " is-selected" : ""}">
      <button class="content-card-open" type="button" data-content-source="${escapeHtml(source.id)}">
        <span class="content-card-icon">${source.preview_url ? `<img src="${escapeHtml(previewUrl(source.preview_url))}" alt="" loading="lazy" decoding="async" width="56" height="56">` : escapeHtml(category.icon)}</span>
        <span class="content-card-title"><small>${escapeHtml(category.label)}</small><strong>${escapeHtml(contentSourceName(source))}</strong></span>
        ${contentVariantBadge(source)}
      </button>
      <div class="content-card-body"><span class="content-impact${source.has_gameplay ? " is-gameplay" : ""}">${escapeHtml(contentImpactLabel(source))}</span><p>${escapeHtml(source.content_summary || uiText("查看详情，确认包含的内容。"))}</p><div class="pack-info">${contentTagsMarkup(source)}</div>${source.selection_note ? `<p class="content-adaptation-note">${escapeHtml(source.selection_note)}</p>` : ""}</div>
      <label class="content-card-selection"><span>${source.needs_adaptation && !source.selected ? uiText("请选用适配组合") : variant ? `${variant.label} · ${source.selected ? uiText("当前版本") : uiText("选择此版")}` : source.selected ? uiText("已选 · 点击移出") : uiText("加入本次组合")}</span><input data-content-toggle="${escapeHtml(source.id)}" data-blocked="${blocked}" aria-label="${escapeHtml(contentSourceName(source))}" type="${variant ? "radio" : "checkbox"}"${variant ? ` name="card-variant-${escapeHtml(variant.key)}"` : ""}${source.selected ? " checked" : ""}${busy || blocked ? " disabled" : ""}></label>
    </article>`;
  }).join("") : uiText('<p class="empty-list">没有符合条件的内容，可切换分类或清空搜索。</p>');
}

function browseContent() {
  utilityPage = "";
  showContentBrowser = true;
  showGallery = false;
  selectedContent = "";
  selectedHero = "";
  renderHeroes();
  renderWorkspace();
}

function heroImage(hero, className = "") {
  return hero?.preview_url
    ? `<img class="${className}" src="${escapeHtml(previewUrl(hero.preview_url))}" alt="" loading="lazy" decoding="async" width="80" height="80">`
    : `<span class="portrait-fallback">${escapeHtml(initials(heroId(hero)))}</span>`;
}

function renderPlayMode() {
  if (!appState?.mod_heroes) {
    elements.playModeTitle.textContent = uiText("需要重启管理器");
    elements.playModeHint.textContent = uiText("请退出旧管理器并从启动器重新打开，载入职业预设和头像加速功能。");
    elements.modHeroesToggle.textContent = uiText("重启后可用");
    return;
  }
  const mode = appState?.mod_heroes || { enabled: true, presets: [], selected_preset: "" };
  const enabled = mode.enabled !== false;
  elements.playModeTitle.textContent = enabled ? uiText("Mod职业游玩") : uiText("原版职业皮肤");
  elements.playModeHint.textContent = enabled
    ? uiText("原版职业皮肤与其他内容保留。含Mod角色的存档请保持对应预设开启；切换后请比对并应用。")
    : uiText("Mod角色选择仍保留，原版皮肤与其他内容不变。此模式用于原版职业存档；请比对并应用。");
  elements.modHeroesToggle.textContent = enabled ? uiText("Mod角色已开启 · 点击关闭") : uiText("一键开启Mod角色");
  elements.modHeroesToggle.setAttribute("aria-checked", String(enabled));
  elements.modHeroesToggle.classList.toggle("is-off", !enabled);
  elements.modHeroPreset.innerHTML = mode.presets.map((preset) => uiTemplate`<option value="${escapeHtml(preset.id)}"${preset.id === mode.selected_preset ? " selected" : ""}>${escapeHtml(preset.name)} · ${preset.hero_count} 位角色</option>`).join("");
}

function renderGallery() {
  const heroes = filteredHeroes().filter((hero) => galleryFilter === "all"
    || (galleryFilter === "official" && isOfficialHero(hero))
    || (galleryFilter === "mod" && !isOfficialHero(hero))
    || (galleryFilter === "active" && hero.active))
    .sort((left, right) => Number(right.active) - Number(left.active));
  elements.galleryCount.textContent = String(heroes.length);
  elements.galleryFilters.querySelectorAll("[data-gallery-filter]").forEach((button) => {
    button.setAttribute("aria-pressed", String(button.dataset.galleryFilter === galleryFilter));
  });
  elements.heroGalleryGrid.innerHTML = heroes.length ? heroes.map((hero) => `
    <button class="hero-tile${hero.active ? " is-active" : ""}" type="button" data-gallery-hero="${escapeHtml(hero.hero)}" role="listitem" title="${escapeHtml(hero.source_title || hero.display_name)}">
      <span class="hero-tile-portrait">${heroImage(hero)}</span>
      <strong>${escapeHtml(hero.display_name)}</strong>
      <span class="hero-tile-id">${escapeHtml(hero.hero)}</span>
      <span class="hero-tile-status">${hero.active ? uiText("✓ 已选") : uiTemplate`${visibleHeroPacks(hero.hero).length} 个外观`}</span>
    </button>`).join("") : uiText('<p class="empty-list">没有匹配的角色</p>');
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function initials(value) {
  const pieces = String(value || "?").replaceAll("_", " ").trim().split(/\s+/);
  return pieces.map((part) => part[0] || "").join("").slice(0, 2).toUpperCase() || "?";
}

function previewUrl(url) {
  if (!url) return "";
  return `${url}${url.includes("?") ? "&" : "?"}token=${encodeURIComponent(token)}`;
}

function warningLabel(item) {
  if (typeof item === "string") return item;
  if (!item || typeof item !== "object") return uiText("未知共享资源警告");
  return item.message || item.path || item.kind || JSON.stringify(item);
}

const OFFICIAL_HERO_NAMES = {
  abomination: uiText("变形者"),
  antiquarian: uiText("古董商"),
  arbalest: uiText("弩手"),
  bounty_hunter: uiText("赏金猎人"),
  crusader: uiText("十字军"),
  duelist: uiText("决斗家"),
  flagellant: uiText("苦修者"),
  grave_robber: uiText("盗墓贼"),
  hellion: uiText("恶女"),
  highwayman: uiText("强盗"),
  houndmaster: uiText("驯兽师"),
  jester: uiText("小丑"),
  leper: uiText("麻风病人"),
  man_at_arms: uiText("老兵"),
  musketeer: uiText("火枪手"),
  occultist: uiText("神秘学者"),
  plague_doctor: uiText("瘟疫医生"),
  runaway: uiText("逃离者"),
  shieldbreaker: uiText("破盾者"),
  vestal: uiText("修女")
};

const CONTENT_CATEGORIES = [
  { id: "rules", label: uiText("玩法调整"), icon: "⚙" },
  { id: "trinket", label: uiText("饰品与装备"), icon: "✧" },
  { id: "quirk", label: uiText("怪癖与养成"), icon: "✦" },
  { id: "enemy", label: uiText("敌人与战斗扩展"), icon: "⚔" },
  { id: "patch", label: uiText("遭遇与规则补丁"), icon: "↳" },
  { id: "hero_addon", label: uiText("角色附加皮肤"), icon: "♙" },
  { id: "monster", label: uiText("怪物外观"), icon: "☠" },
  { id: "town", label: uiText("城镇与建筑"), icon: "⌂" },
  { id: "ui", label: uiText("界面与加载图"), icon: "▣" },
  { id: "dungeon", label: uiText("地牢场景"), icon: "◆" },
  { id: "audio", label: uiText("音频"), icon: "♫" },
  { id: "other", label: uiText("其他内容"), icon: "◇" },
];

function contentSources() {
  const sources = Array.isArray(appState?.content_sources) ? appState.content_sources : [];
  return sources.filter((source) => elements.showDuplicatesToggle.checked || !source.duplicate_of || source.selected);
}

function visibleHeroPacks(hero) {
  return (appState?.packs?.[hero] || []).filter((pack) => elements.showDuplicatesToggle.checked || !pack.duplicate_of || pack.active || pack.id === appState?.last_build_packs?.[hero]);
}

function contentCategoryInfo(source) {
  const rawId = String(source?.category || "other").toLocaleLowerCase();
  const id = rawId === "monster_skin" ? "monster" : (rawId === "town_building" ? "town" : rawId);
  return CONTENT_CATEGORIES.find((category) => category.id === id)
    || { id, label: source?.category_label || uiText("其他内容"), icon: "◇" };
}

function contentSourceName(source) {
  return String(source?.name || source?.title || source?.id || uiText("未命名内容包"));
}

function contentVariantInfo(source) {
  if (!source || typeof source !== "object") return null;
  const group = String(source.variant_group ?? source.variantGroup ?? "").trim();
  const rawLabel = String(source.variant_label ?? source.variantLabel ?? "").trim();
  if (!group || !rawLabel) return null;
  const normalized = rawLabel.toLocaleLowerCase();
  const label = normalized === "nsfw" ? "NSFW" : normalized === "sfw" ? "SFW" : rawLabel.toUpperCase();
  const rawOrder = Number(source.variant_order ?? source.variantOrder);
  const order = Number.isFinite(rawOrder) ? rawOrder : (label === "NSFW" ? 0 : label === "SFW" ? 1 : 99);
  return {
    group,
    key: group.toLocaleLowerCase(),
    label,
    order,
    directDlcTarget: source.direct_dlc_target ?? source.directDlcTarget ?? "",
  };
}

function contentVariantBadge(source, extraClass = "") {
  const variant = contentVariantInfo(source);
  if (!variant) return "";
  const labelClass = variant.label.toLocaleLowerCase() === "nsfw" ? "is-nsfw"
    : variant.label.toLocaleLowerCase() === "sfw" ? "is-sfw" : "is-custom";
  return `<span class="variant-badge ${labelClass}${extraClass ? ` ${extraClass}` : ""}" title="${escapeHtml(variant.group)}">${escapeHtml(variant.label)}</span>`;
}

function orderedContentSources(sources) {
  const ordered = [];
  const handledGroups = new Set();
  for (const source of sources) {
    const variant = contentVariantInfo(source);
    if (!variant) {
      ordered.push(source);
      continue;
    }
    if (handledGroups.has(variant.key)) continue;
    handledGroups.add(variant.key);
    const group = sources
      .filter((candidate) => contentVariantInfo(candidate)?.key === variant.key)
      .sort((left, right) => {
        const leftVariant = contentVariantInfo(left);
        const rightVariant = contentVariantInfo(right);
        return leftVariant.order - rightVariant.order
          || contentSourceName(left).localeCompare(contentSourceName(right), undefined, { numeric: true });
      });
    ordered.push(...group);
  }
  return ordered;
}

function formatBytes(value) {
  let bytes = Number(value || 0);
  if (!Number.isFinite(bytes) || bytes < 0) bytes = 0;
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB"];
  let unit = -1;
  do {
    bytes /= 1024;
    unit += 1;
  } while (bytes >= 1024 && unit < units.length - 1);
  return `${bytes >= 10 ? bytes.toFixed(1) : bytes.toFixed(2)} ${units[unit]}`;
}

function heroId(value) {
  if (typeof value === "string" || typeof value === "number") return String(value).trim();
  if (!value || typeof value !== "object") return "";
  return String(value.hero ?? value.hero_id ?? value.id ?? value.identifier ?? value.name ?? "").trim();
}

function heroDisplayName(value, fallbackId = "") {
  const id = heroId(value) || String(fallbackId || "").trim();
  if (englishUI && OFFICIAL_HERO_NAMES[id.toLowerCase()]) return OFFICIAL_HERO_NAMES[id.toLowerCase()];
  if (value && typeof value === "object") {
    const label = value.display_name ?? value.displayName ?? value.title ?? value.label;
    if (label && String(label).trim()) return String(label).trim();
  }
  const known = appState?.heroes?.find((row) => heroId(row).toLocaleLowerCase() === id.toLocaleLowerCase());
  if (known?.display_name) return String(known.display_name);
  return OFFICIAL_HERO_NAMES[id.toLocaleLowerCase()] || id.replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase()) || uiText("未命名英雄");
}

function normalizeHeroRefs(values) {
  const rawValues = Array.isArray(values) ? values : (values ? [values] : []);
  const seen = new Set();
  return rawValues.map((value) => {
    const id = heroId(value);
    if (!id) return null;
    const key = id.toLocaleLowerCase();
    if (seen.has(key)) return null;
    seen.add(key);
    return { id, name: heroDisplayName(value, id) };
  }).filter(Boolean);
}

async function api(path, options = {}) {
  const headers = { "X-Skin-Manager-Token": token, "Accept-Language": englishUI ? "en" : "zh-CN" };
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  let response;
  try {
    response = await fetch(path, {
      method: options.method || "GET",
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      cache: "no-store"
    });
  } catch (error) {
    throw new Error(uiText("无法连接本地管理器。请重新双击应用启动。"), { cause: error });
  }
  let payload = {};
  try {
    payload = await response.json();
  } catch (_) {
    payload = {};
  }
  localizeResponse(payload);
  if (!response.ok) throw new Error(payload.error || uiTemplate`操作失败（HTTP ${response.status}）`);
  return payload;
}

function setConnection(connected, label) {
  elements.connectionState.classList.toggle("is-loading", !connected);
  elements.connectionState.classList.toggle("is-online", connected);
  elements.connectionState.classList.toggle("is-error", !connected);
  elements.connectionState.innerHTML = `<i></i>${escapeHtml(label)}`;
}

function setBusy(value, title = uiText("正在处理…"), detail = uiText("请稍候")) {
  busy = value;
  languageSwitch.disabled = value;
  elements.loadingOverlay.hidden = !value;
  elements.loadingText.textContent = title;
  elements.loadingDetail.textContent = detail;
  [elements.importSkinBtn, elements.manageLibraryBtn, elements.rescanBtn, elements.openOutputBtn, elements.quitBtn,
    elements.deactivateBtn, elements.confirmBuildBtn, elements.renameContentBtn, elements.removeContentBtn,
    elements.recoverDeploymentBtn, elements.showDuplicatesToggle].forEach((button) => {
    button.disabled = value;
  });
  const currentContent = appState?.content_sources?.find((source) => source.id === selectedContent);
  elements.contentEnabledToggle.disabled = value || Boolean(currentContent?.needs_adaptation && !currentContent.selected);
  elements.contentFilter.disabled = value;
  elements.contentBrowserGrid.querySelectorAll("[data-content-toggle]").forEach((control) => { control.disabled = value || control.dataset.blocked === "true"; });
  [elements.modHeroPreset, elements.saveModHeroPresetBtn, elements.modHeroesToggle].forEach((control) => { control.disabled = value || !appState?.mod_heroes; });
  elements.buildBtn.disabled = value || Boolean(appState?.game_running);
}

function showError(message) {
  elements.errorBannerText.textContent = String(message || uiText("发生未知错误"));
  elements.errorBanner.hidden = false;
  setConnection(false, uiText("需要处理"));
}

function clearError() {
  elements.errorBanner.hidden = true;
  if (appState) setConnection(true, uiText("本地连接"));
}

function toast(message, kind = "success") {
  const node = document.createElement("div");
  node.className = `toast is-${kind}`;
  node.innerHTML = `<span class="toast-mark">${kind === "success" ? "✓" : "!"}</span><span>${escapeHtml(message)}</span>`;
  elements.toastRegion.appendChild(node);
  window.setTimeout(() => node.remove(), 4200);
}

function isOfficialHero(hero) {
  const id = heroId(hero).toLocaleLowerCase();
  return hero?.official === true || hero?.category === "official" || Boolean(OFFICIAL_HERO_NAMES[id]);
}

function filteredHeroes() {
  if (!appState) return [];
  const needle = elements.heroSearch.value.trim().toLocaleLowerCase();
  if (!needle) return appState.heroes;
  return appState.heroes.filter((hero) =>
    `${hero.hero} ${hero.display_name} ${hero.label || ""} ${(appState.packs[hero.hero] || []).map((pack) => pack.title).join(" ")}`.toLocaleLowerCase().includes(needle)
  );
}

function filteredContentSources() {
  const sources = contentSources();
  const needle = elements.heroSearch.value.trim().toLocaleLowerCase();
  if (!needle) return sources;
  return sources.filter((source) => {
    const category = contentCategoryInfo(source);
    const variant = contentVariantInfo(source);
    const roots = Array.isArray(source?.roots) ? source.roots.join(" ") : "";
    const items = Array.isArray(source?.items) ? source.items.map(contentItemLabel).join(" ") : "";
    return `${contentSourceName(source)} ${source?.id || ""} ${category.label} ${variant?.group || ""} ${variant?.label || ""} ${roots} ${items} ${(source.content_tags || []).join(" ")} ${source.content_summary || ""}`
      .toLocaleLowerCase().includes(needle);
  });
}

function renderHeroItem(hero) {
  const id = heroId(hero);
  const name = heroDisplayName(hero, id);
  return uiTemplate`
    <button class="hero-item${id === selectedHero ? " is-selected" : ""}" type="button" data-hero="${escapeHtml(id)}">
      <span class="hero-avatar-small">${heroImage(hero)}</span>
      <span class="hero-item-copy">
        <span class="hero-item-name">${escapeHtml(name)}</span>
        <span class="hero-item-meta">${escapeHtml(id)} · ${escapeHtml(visibleHeroPacks(id).length)} 个包</span>
      </span>
      <span class="hero-item-state${hero.active ? " is-active" : ""}" title="${hero.active ? uiText("已有活动骨骼包") : uiText("未配置")}">${hero.active ? "✓" : "·"}</span>
    </button>
  `;
}

function renderHeroGroup(title, heroes, options = {}) {
  if (!heroes.length) return "";
  const { collapsible = false, collapsed = false } = options;
  const groupId = collapsible ? "mod" : "official";
  return `
    <section class="hero-group${collapsed ? " is-collapsed" : ""}" aria-labelledby="hero-group-${groupId}">
      <button class="hero-group-heading${collapsible ? " is-toggle" : ""}" type="button"${collapsible ? ` data-toggle-group="${groupId}" aria-expanded="${!collapsed}"` : ""}>
        <span class="hero-group-heading-copy">
          ${collapsible ? `<span class="hero-group-chevron" aria-hidden="true">⌄</span>` : ""}
          <span id="hero-group-${groupId}" class="hero-group-title">${escapeHtml(title)}</span>
        </span>
        <span class="hero-group-count">${escapeHtml(heroes.length)}</span>
      </button>
      <div class="hero-group-items"${collapsed ? " hidden" : ""}>
        ${heroes.map(renderHeroItem).join("")}
      </div>
    </section>
  `;
}

function renderContentItem(source) {
  const id = String(source?.id || "");
  const category = contentCategoryInfo(source);
  const selected = id === selectedContent;
  const enabled = source?.selected === true;
  const variant = contentVariantInfo(source);
  const variantMarkup = contentVariantBadge(source);
  const stateTitle = enabled
    ? (variant ? uiTemplate`当前${variant.label}版本` : uiText("已加入生成 Mod"))
    : (variant ? uiTemplate`选择${variant.label}版本` : uiText("未勾选"));
  return `
    <button class="hero-item content-nav-item${selected ? " is-selected" : ""}" type="button" data-content-source="${escapeHtml(id)}">
      <span class="hero-avatar-small content-nav-icon">${escapeHtml(category.icon)}</span>
      <span class="hero-item-copy">
        <span class="hero-item-name content-item-name"><span class="content-item-name-text">${escapeHtml(contentSourceName(source))}</span>${variantMarkup}</span>
        <span class="hero-item-meta">${escapeHtml(contentImpactLabel(source))}${enabled ? uiText(" · 已选") : ""}</span>
      </span>
      <span class="hero-item-state${enabled ? " is-active" : ""}" title="${escapeHtml(stateTitle)}">${enabled ? "✓" : "·"}</span>
    </button>
  `;
}

function renderContentGroup(category, sources, searching) {
  if (!sources.length) return "";
  sources = orderedContentSources(sources);
  const expanded = searching || expandedContentCategories.has(category.id)
    || sources.some((source) => String(source?.id || "") === selectedContent);
  return `
    <section class="hero-group content-group${expanded ? "" : " is-collapsed"}" aria-labelledby="content-group-${escapeHtml(category.id)}">
      <button class="hero-group-heading is-toggle" type="button" data-toggle-content-group="${escapeHtml(category.id)}" aria-expanded="${expanded}">
        <span class="hero-group-heading-copy">
          <span class="hero-group-chevron" aria-hidden="true">⌄</span>
          <span id="content-group-${escapeHtml(category.id)}" class="hero-group-title">${escapeHtml(category.label)}</span>
        </span>
        <span class="hero-group-count">${escapeHtml(sources.length)}</span>
      </button>
      <div class="hero-group-items"${expanded ? "" : " hidden"}>${sources.map(renderContentItem).join("")}</div>
    </section>
  `;
}

function sourceRecord(sourceId) {
  const wanted = String(sourceId || "").trim();
  if (!wanted) return null;
  return (Array.isArray(appState?.sources) ? appState.sources : [])
    .find((source) => String(source?.id || "") === wanted) || null;
}

function isManagedSource(sourceId, pack = null) {
  const source = sourceRecord(sourceId);
  if (pack?.removable === true) return true;
  if (String(pack?.source_kind || "").toLocaleLowerCase() === "library") return true;
  return String(source?.kind || "").toLocaleLowerCase() === "library";
}

function renderHeroes() {
  if (showContentBrowser) renderContentBrowser();
  if (showGallery) renderGallery();
  const heroes = filteredHeroes();
  const content = filteredContentSources();
  elements.heroCount.textContent = String(heroes.length + content.length);
  elements.clearSearchBtn.hidden = !elements.heroSearch.value;
  if (!heroes.length && !content.length) {
    elements.heroList.innerHTML = uiText('<div class="empty-list">没有匹配的英雄或内容包</div>');
    return;
  }
  const official = heroes.filter(isOfficialHero);
  const mods = heroes.filter((hero) => !isOfficialHero(hero));
  const searching = Boolean(elements.heroSearch.value.trim());
  const showMods = modHeroesExpanded || searching || mods.some((hero) => hero.hero === selectedHero);
  const contentGroups = CONTENT_CATEGORIES.map((category) =>
    renderContentGroup(
      category,
      content.filter((source) => contentCategoryInfo(source).id === category.id),
      searching,
    )
  ).filter(Boolean);
  const uncategorized = content.filter((source) =>
    !CONTENT_CATEGORIES.some((category) => category.id === contentCategoryInfo(source).id)
  );
  if (uncategorized.length) {
    contentGroups.push(renderContentGroup({ id: "other", label: uiText("其他内容"), icon: "◇" }, uncategorized, searching));
  }
  elements.heroList.innerHTML = [
    renderHeroGroup(uiText("原版角色"), official),
    renderHeroGroup(uiText("Mod 角色"), mods, { collapsible: true, collapsed: !showMods }),
    contentGroups.length ? uiText('<div class="sidebar-section-divider"><span>可选资源包</span></div>') : "",
    ...contentGroups,
  ].join("");
  elements.heroList.querySelectorAll("[data-hero]").forEach((button) => {
    button.addEventListener("click", () => selectHero(button.dataset.hero));
  });
  elements.heroList.querySelectorAll("[data-toggle-group]").forEach((button) => {
    button.addEventListener("click", () => {
      modHeroesExpanded = !modHeroesExpanded;
      renderHeroes();
    });
  });
  elements.heroList.querySelectorAll("[data-content-source]").forEach((button) => {
    button.addEventListener("click", () => selectContent(button.dataset.contentSource));
  });
  elements.heroList.querySelectorAll("[data-toggle-content-group]").forEach((button) => {
    button.addEventListener("click", () => {
      const category = button.dataset.toggleContentGroup;
      if (expandedContentCategories.has(category)) expandedContentCategories.delete(category);
      else expandedContentCategories.add(category);
      renderHeroes();
    });
  });
}

function renderWorkspace() {
  if (utilityPage || showGallery || showContentBrowser || selectedContent || !selectedHero) motionPreview.select(null);
  const section = utilityPage || (showContentBrowser || selectedContent ? "content" : "heroes");
  const tabs = [
    ["heroes", elements.browseHeroesBtn, uiText("英雄外观")],
    ["content", elements.browseContentBtn, uiText("内容 Mod")],
    ["presets", elements.presetsPageBtn, uiText("职业预设")],
    ["tools", elements.toolsPageBtn, uiText("资料管理")],
  ];
  for (const [key, button, title] of tabs) {
    if (key === section) {
      button.setAttribute("aria-current", "page");
      elements.sectionTitle.textContent = title;
    } else button.removeAttribute("aria-current");
  }
  elements.presetsPage.hidden = section !== "presets";
  elements.toolsPage.hidden = section !== "tools";
  elements.heroSearch.closest("label").hidden = section === "presets";
  if (utilityPage) {
    for (const view of [elements.heroGallery, elements.contentBrowser, elements.heroWorkspace, elements.contentWorkspace, elements.emptyState]) view.hidden = true;
    return;
  }

  elements.contentBrowser.hidden = !showContentBrowser;
  if (showContentBrowser) {
    elements.heroGallery.hidden = true;
    elements.emptyState.hidden = true;
    elements.heroWorkspace.hidden = true;
    elements.contentWorkspace.hidden = true;
    renderContentBrowser();
    return;
  }
  elements.heroGallery.hidden = !showGallery;
  if (showGallery) {
    elements.emptyState.hidden = true;
    elements.heroWorkspace.hidden = true;
    elements.contentWorkspace.hidden = true;
    renderGallery();
    return;
  }
  if (selectedContent) {
    renderContentWorkspace();
    return;
  }
  const hero = appState?.heroes.find((item) => item.hero === selectedHero);
  if (!hero) {
    elements.emptyState.hidden = false;
    elements.heroWorkspace.hidden = true;
    elements.contentWorkspace.hidden = true;
    return;
  }
  const packs = visibleHeroPacks(selectedHero);
  const activePack = packs.find((pack) => pack.active);
  if (!packs.some((pack) => pack.id === selectedPack)) selectedPack = activePack?.id || packs[0]?.id || "";

  motionPreview.select(packs.find(pack => pack.id === selectedPack));
  elements.emptyState.hidden = true;
  elements.heroWorkspace.hidden = false;
  elements.contentWorkspace.hidden = true;
  elements.heroAvatar.innerHTML = heroImage(hero);
  elements.heroName.textContent = hero.display_name;
  elements.heroMeta.textContent = englishUI
    ? `${hero.hero} · ${packs.length} skin pack${packs.length === 1 ? "" : "s"} · select one at a time`
    : uiTemplate`${hero.hero} · ${packs.length} 个完整骨骼包 · 每次可选一套`;
  const recorded = appState.last_build_packs != null;
  const previousId = appState.last_build_packs?.[selectedHero] || "";
  const selectedId = hero.active_pack_id || "";
  const changed = recorded && previousId !== selectedId;
  const packTitle = (id) => packs.find((pack) => pack.id === id)?.title || id;
  elements.lastBuildName.textContent = recorded ? packTitle(previousId) || uiText("未选用骨骼包") : uiText("暂无可用记录");
  elements.selectionName.textContent = packTitle(selectedId) || uiText("未选用骨骼包");
  elements.choiceLabel.textContent = changed ? uiText("本次选择 · 待应用") : uiText("本次选择");
  elements.selectionStrip.classList.toggle("has-change", changed);
  elements.deactivateBtn.hidden = !selectedId;
  elements.packCount.textContent = String(packs.length);
  elements.packHint.textContent = [changed ? uiText("点击「比对并应用」查看全部更改。") : "", hero.selection_note]
    .filter(Boolean).join(" ");

  if (!packs.length) {
    elements.packList.innerHTML = uiText('<div class="empty-list">该英雄没有扫描到完整骨骼包</div>');
    return;
  }
  elements.packList.innerHTML = packs.map((pack) => {
    const wasApplied = pack.id === previousId;
    const status = pack.active && wasApplied ? uiText("已应用") : wasApplied ? uiText("上次已应用")
      : pack.active ? (recorded ? uiText("待应用") : uiText("已选择")) : pack.remembered ? uiText("预设已记住") : uiText("可选择");
    const warnings = Array.isArray(pack.shared_warnings) ? pack.shared_warnings : [];
    const external = Array.isArray(pack.external_resource_roots) ? pack.external_resource_roots : [];
    const slots = Array.isArray(pack.original_slots) && pack.original_slots.length ? pack.original_slots.join(", ") : uiText("无");
    const completenessLabel = String(pack.completeness_label || uiText("槽位未知"));
    const completenessHint = String(pack.completeness_hint || uiText("选择前建议先预览或检查来源。"));
    const featureTags = Array.isArray(pack.feature_tags) ? pack.feature_tags : [uiText("完整骨骼包")];
    const sourceId = String(pack.source_id || "");
    const canManage = isManagedSource(sourceId, pack);
    const image = pack.preview_url
      ? uiTemplate`<img src="${escapeHtml(previewUrl(pack.preview_url))}" alt="${escapeHtml(pack.title)} 名册头像" loading="lazy" decoding="async">`
      : '<span class="preview-placeholder">✦</span>';
    return uiTemplate`
      <article class="pack-card${pack.id === selectedPack ? " is-selected" : ""}${pack.active ? " is-active" : ""}" role="listitem" tabindex="0" data-pack-id="${escapeHtml(pack.id)}">
        ${pack.preview_url
          ? uiTemplate`<button class="pack-preview" type="button" data-portrait aria-label="放大 ${escapeHtml(pack.title)} 的预览图" title="放大预览图">${image}<span aria-hidden="true">⤢</span></button>`
          : `<div class="pack-preview">${image}</div>`}
        <div class="pack-card-body">
          <div class="pack-card-heading">
            <div><div class="pack-card-title" title="${escapeHtml(pack.title)}">${escapeHtml(pack.title)}</div><div class="pack-slot-line" title="${escapeHtml(completenessHint)}">${escapeHtml(completenessLabel)} · 槽位 ${escapeHtml(slots)}</div></div>
            <span class="pack-status${wasApplied ? " is-active" : pack.active ? " is-pending" : ""}">${status}</span>
          </div>
          ${pack.animation_slots?.length && !pack.motion_slots?.length ? uiTemplate`<div class="animation-preview">
            <label>槽位 <select aria-label="夜萤动画预览槽位">${pack.animation_slots.map(slot => `<option>${escapeHtml(slot)}</option>`).join("")}</select></label>
            <button class="button button-small button-subtle" type="button" data-animation="${escapeHtml(pack.id)}">独立查看器 ↗</button>
          </div>` : ""}
          <div class="pack-card-footer">
            <details class="pack-details">
              <summary>详情</summary>
              <div class="pack-details-body">
                <div class="pack-card-id">${escapeHtml(sourceId || uiText("本地来源"))}</div>
                <div class="pack-source" title="${escapeHtml(pack.source_dir)}"><span>来源：</span>${escapeHtml(pack.source_dir || uiText("未知目录"))}</div>
                <div class="pack-info">
                  <span class="info-chip completeness-chip" title="${escapeHtml(completenessHint)}">完整度 ${escapeHtml(completenessLabel)}</span>
                  ${featureTags.map((tag) => `<span class="info-chip feature-chip">${escapeHtml(tag)}</span>`).join("")}
                  <span class="info-chip">原槽位 ${escapeHtml(slots)}</span>
                  ${external.map((root) => uiTemplate`<span class="info-chip">外部 ${escapeHtml(root)}</span>`).join("")}
                  ${warnings.length ? uiTemplate`<span class="info-chip warning">${warnings.length} 项共享资源提示</span>` : uiText('<span class="info-chip">未发现共享资源提示</span>')}
                </div>
                ${warnings.length ? `<div class="pack-warnings" title="${escapeHtml(warnings.map(warningLabel).join("\n"))}"><span>!</span><span>${escapeHtml(warningLabel(warnings[0]))}${warnings.length > 1 ? uiTemplate` 等 ${warnings.length} 项` : ""}</span></div>` : ""}
                ${external.length ? uiTemplate`<div class="pack-external" title="${escapeHtml(external.join(", "))}">顶层资源：${escapeHtml(external.join(", "))}</div>` : ""}
                ${canManage ? uiTemplate`<div class="pack-management-row"><span>管理此来源</span><span class="pack-management-actions"><button class="button button-small button-subtle" type="button" data-rename-pack="${escapeHtml(sourceId)}" data-rename-name="${escapeHtml(pack.title || sourceId)}">重命名</button><button class="button button-small button-danger" type="button" data-remove-pack="${escapeHtml(sourceId)}" data-remove-name="${escapeHtml(pack.title || sourceId)}">移除</button></span></div>` : ""}
              </div>
            </details>
            <span class="pack-card-actions"><button class="button button-small ${pack.active ? "button-subtle" : "button-primary"}" type="button" data-activate="${escapeHtml(pack.id)}" ${pack.active ? "disabled" : ""}>${pack.active ? uiText("已选择") : !isOfficialHero(hero) && appState.mod_heroes?.enabled === false ? uiText("开启Mod角色并选择") : uiText("选用此包")}</button></span>
          </div>
        </div>
      </article>
    `;
  }).join("");

  elements.packList.querySelectorAll("[data-pack-id]").forEach((card) => {
    const choose = () => {
      selectedPack = card.dataset.packId;
      renderWorkspace();
    };
    card.addEventListener("click", (event) => {
      if (!event.target.closest("button, select, label, details")) choose();
    });
    card.addEventListener("keydown", (event) => {
      if (event.target === card && (event.key === "Enter" || event.key === " ")) choose();
    });
  });
  elements.packList.querySelectorAll("[data-portrait]").forEach(button => {
    button.addEventListener("click", () => {
      const thumbnail = button.querySelector("img");
      const image = document.getElementById("portraitLarge");
      image.src = thumbnail.currentSrc || thumbnail.src;
      image.alt = thumbnail.alt;
      document.getElementById("portraitTitle").textContent = button.closest(".pack-card").querySelector(".pack-card-title").textContent;
      document.getElementById("portraitDialog").showModal();
    });
  });
  elements.packList.querySelectorAll("[data-animation]").forEach((button) => {
    button.addEventListener("click", () => openStandaloneMotion(button.dataset.animation,
      button.closest(".animation-preview").querySelector("select").value));
  });
  elements.packList.querySelectorAll("[data-activate]").forEach((button) => {
    button.addEventListener("click", () => activatePack(button.dataset.activate));
  });
  elements.packList.querySelectorAll("[data-rename-pack]").forEach((button) => {
    button.addEventListener("click", () => renameLibrarySource(button.dataset.renamePack, button.dataset.renameName));
  });
  elements.packList.querySelectorAll("[data-remove-pack]").forEach((button) => {
    button.addEventListener("click", () => removeLibrarySource(button.dataset.removePack, button.dataset.removeName));
  });
}

function contentItemLabel(item) {
  if (typeof item === "string" || typeof item === "number") return String(item);
  if (!item || typeof item !== "object") return "";
  return String(item.name || item.label || item.id || item.path || "");
}

function renderContentWorkspace() {
  const source = contentSources().find((item) => String(item?.id || "") === selectedContent);
  elements.heroWorkspace.hidden = true;
  if (!source) {
    selectedContent = "";
    elements.contentWorkspace.hidden = true;
    elements.emptyState.hidden = false;
    return;
  }
  const category = contentCategoryInfo(source);
  const variant = contentVariantInfo(source);
  const enabled = source.selected === true;
  const directDlcTarget = Boolean(variant?.directDlcTarget || source.direct_dlc_target || source.directDlcTarget);
  const roots = Array.isArray(source.roots) ? source.roots : [];
  const items = (Array.isArray(source.items) ? source.items : [])
    .map(contentItemLabel).filter(Boolean);
  elements.emptyState.hidden = true;
  elements.contentWorkspace.hidden = false;
  elements.contentAvatar.textContent = category.icon;
  elements.contentCategoryKicker.textContent = `${category.label.toLocaleUpperCase()} / OPTIONAL CONTENT`;
  elements.contentName.textContent = contentSourceName(source);
  elements.contentImpact.textContent = contentImpactLabel(source);
  elements.contentSummary.textContent = source.content_summary || uiText("请查看包内内容后选择。");
  elements.contentTags.innerHTML = contentTagsMarkup(source);
  elements.contentSelectionNote.textContent = source.selection_note || "";
  elements.contentSelectionNote.hidden = !source.selection_note;
  elements.contentRelatedHeroes.innerHTML = (source.related_heroes || []).filter((id) => appState.heroes.some((h) => h.hero === id)).map((id) => uiTemplate`<button class="button button-small button-subtle" type="button" data-related-hero="${escapeHtml(id)}">查看 ${escapeHtml(heroDisplayName(id))} 的完整组合 →</button>`).join("");
  elements.contentVariantBadge.textContent = variant?.label || "";
  elements.contentVariantBadge.classList.toggle("is-nsfw", variant?.label === "NSFW");
  elements.contentVariantBadge.classList.toggle("is-sfw", variant?.label === "SFW");
  elements.contentVariantBadge.classList.toggle("is-custom", Boolean(variant && !["NSFW", "SFW"].includes(variant.label)));
  elements.contentVariantBadge.hidden = !variant;
  elements.contentMeta.textContent = variant
    ? `${String(source.id || source.path || uiText("受管理的 DLC 内容包"))} · ${variant.group}`
    : String(source.id || source.path || uiText("受管理的 DLC 内容包"));
  elements.contentActiveBadge.innerHTML = `<span></span>${variant ? uiTemplate`当前${escapeHtml(variant.label)}版本` : uiText("已加入构建")}`;
  elements.contentActiveBadge.hidden = !enabled;
  elements.contentToggleRow.classList.toggle("is-variant", Boolean(variant));
  elements.contentToggleLabel.textContent = variant ? uiText("版本选择") : uiText("生成选项");
  elements.contentToggleTitle.textContent = variant ? uiText("选择此版本") : uiText("包含在生成 Mod 中");
  elements.contentToggleHint.textContent = directDlcTarget
    ? uiText("选择后点击“比对并应用”，会先恢复原版再替换官方 DLC 文件。")
    : uiText("选择后点击“比对并应用”生效。");
  elements.contentToggleControl.title = variant ? uiTemplate`选择${variant.label}版本` : uiText("包含在生成 Mod 中");
  elements.contentEnabledToggle.type = variant ? "radio" : "checkbox";
  if (variant) {
    elements.contentEnabledToggle.name = `content-variant-${variant.key}`;
    elements.contentEnabledToggle.setAttribute("aria-label", uiTemplate`选择${variant.label}版本`);
  } else {
    elements.contentEnabledToggle.removeAttribute("name");
    elements.contentEnabledToggle.removeAttribute("aria-label");
  }
  elements.contentEnabledToggle.checked = enabled;
  elements.contentEnabledToggle.disabled = busy || (source.needs_adaptation && !enabled);
  elements.contentCategory.textContent = source.category_label || category.label;
  elements.contentFileCount.textContent = String(source.file_count ?? 0);
  elements.contentSize.textContent = formatBytes(source.total_bytes);
  elements.contentRoots.innerHTML = roots.length
    ? roots.map((root) => `<span class="info-chip">${escapeHtml(root)}</span>`).join("")
    : uiText('<span class="info-chip">未识别顶层资源目录</span>');
  elements.contentItems.innerHTML = items.length
    ? items.slice(0, 40).map((item) => `<span>${escapeHtml(item)}</span>`).join("")
    : uiText('<span class="content-item-empty">此包按完整目录整合</span>');
  if (items.length > 40) elements.contentItems.insertAdjacentHTML("beforeend", uiTemplate`<span>另有 ${items.length - 40} 项…</span>`);
  elements.contentPath.textContent = String(source.path || uiText("路径未返回"));
  elements.contentPath.title = String(source.path || "");
  elements.contentPreview.innerHTML = source.preview_url
    ? uiTemplate`<img src="${escapeHtml(previewUrl(source.preview_url))}" alt="${escapeHtml(contentSourceName(source))} 预览" loading="lazy">`
    : '<span class="preview-placeholder">✦</span>';
  elements.renameContentBtn.disabled = busy;
  elements.removeContentBtn.disabled = busy;
}

function renderState(nextState, preferredHero = selectedHero, preferredContent = selectedContent) {
  if (!languageView && !appState && nextState?.mod_heroes?.enabled === false) galleryFilter = "official";
  const rawHeroes = Array.isArray(nextState?.heroes) ? nextState.heroes : [];
  const heroes = rawHeroes.map((row) => {
    if (row && typeof row === "object" && !Array.isArray(row)) {
      const id = heroId(row);
      return { ...row, hero: id, display_name: heroDisplayName(row, id), pack_count: row.pack_count ?? 0 };
    }
    const id = heroId(row);
    return { hero: id, display_name: heroDisplayName(row, id), pack_count: 0 };
  }).filter((row) => row.hero);
  appState = {
    ...nextState,
    heroes,
    packs: nextState?.packs && typeof nextState.packs === "object" ? nextState.packs : {},
    content_sources: Array.isArray(nextState?.content_sources) ? nextState.content_sources : [],
    stats: nextState?.stats || {},
  };
  const preferredId = heroId(preferredHero);
  const stillExists = appState.heroes.find((hero) => hero.hero.toLocaleLowerCase() === preferredId.toLocaleLowerCase());
  const contentStillExists = appState.content_sources.some((source) => String(source?.id || "") === preferredContent);
  selectedContent = contentStillExists ? preferredContent : "";
  selectedHero = selectedContent || showGallery || showContentBrowser ? "" : (stillExists ? stillExists.hero : (appState.heroes[0]?.hero || ""));
  const stats = appState.stats;
  elements.statusText.textContent = englishUI
    ? `Hero sources: ${stats.sources ?? 0} · Skin packs: ${stats.packs ?? 0} · Content: ${stats.content_selected ?? 0}/${stats.content_sources ?? appState.content_sources.length} · Base mods: ${stats.base_mods_available ?? 0}/${stats.base_mods ?? 0} · Python ${stats.python ?? "—"}`
    : uiTemplate`${stats.sources ?? 0} 个英雄来源 · ${stats.packs ?? 0} 个骨骼包 · 内容包 ${stats.content_selected ?? 0}/${stats.content_sources ?? appState.content_sources.length} 已勾选 · 基础 Mod ${stats.base_mods_available ?? 0}/${stats.base_mods ?? 0} · Python ${stats.python ?? "—"}`;
  elements.outputPath.textContent = appState.output_path || "";
  elements.outputPath.title = appState.output_path || "";
  elements.openOutputBtn.disabled = !appState.output_exists || busy;
  elements.buildBtn.disabled = Boolean(appState.game_running) || busy;
  elements.recoverDeploymentBtn.hidden = !appState.pending_deployments?.length;
  elements.duplicateCount.textContent = stats.duplicate_sources ? `(${stats.duplicate_sources})` : "";
  setConnection(true, uiText("本地连接"));
  clearError();
  renderPlayMode();
  renderHeroes();
  renderWorkspace();
}

function selectHero(hero, packId = "") {
  utilityPage = "";
  showContentBrowser = false;
  showGallery = false;
  selectedContent = "";
  selectedHero = hero;
  selectedPack = packId;
  renderHeroes();
  renderWorkspace();
}

function selectContent(sourceId) {
  utilityPage = "";
  showContentBrowser = false;
  showGallery = false;
  selectedContent = sourceId;
  selectedHero = "";
  selectedPack = "";
  renderHeroes();
  renderWorkspace();
}

async function runOperation(title, path, body, successMessage, detail = uiText("请勿关闭此页面")) {
  if (busy) return;
  clearError();
  setBusy(true, title, detail);
  try {
    const result = await api(path, { method: "POST", body: body || {} });
    const preferredHero = recognizedHeroId(result) || result.imported_hero || result.hero || selectedHero;
    if (result.state) renderState(result.state, preferredHero);
    else if (Array.isArray(result.heroes) && result.packs && result.stats) renderState(result, preferredHero);
    if (successMessage || (successMessage !== false && result.message)) {
      toast(successMessage || result.message);
    }
    return result;
  } catch (error) {
    showError(error.message);
    toast(error.message, "error");
    return null;
  } finally {
    setBusy(false);
    if (appState) elements.openOutputBtn.disabled = !appState.output_exists;
  }
}

function recognitionData(result) {
  const candidates = [result?.recognition, result?.import_summary, result?.recognition_summary, result?.summary];
  return candidates.find((value) => value && typeof value === "object" && !Array.isArray(value)) || {};
}

function recognitionHeroes(result) {
  const recognition = recognitionData(result);
  let values = recognition.heroes ?? recognition.hero_ids ?? recognition.imported_heroes;
  if (values === undefined && result?.source && typeof result.source === "object") {
    values = result.source.heroes;
  }
  if (values === undefined) values = recognition.hero ?? result?.imported_hero ?? result?.hero;
  return normalizeHeroRefs(values);
}

function recognizedHeroId(result) {
  const refs = recognitionHeroes(result);
  if (!refs.length) return "";
  const stateHero = appState?.heroes?.find((row) => heroId(row).toLocaleLowerCase() === refs[0].id.toLocaleLowerCase());
  return stateHero ? heroId(stateHero) : refs[0].id;
}

function resultCount(value, arrayValue) {
  if (Array.isArray(arrayValue) && arrayValue.length) return arrayValue.length;
  const number = Number(value);
  return Number.isFinite(number) && number >= 0 ? number : 0;
}

function importRecognitionSummary(result) {
  const recognition = recognitionData(result);
  const title = recognition.title || recognition.name || result?.source_name || result?.source?.name;
  const refs = recognitionHeroes(result);
  const skinCount = resultCount(
    recognition.skin_count ?? recognition.skins_count ?? result?.skin_count ?? result?.imported_skins,
    recognition.skins,
  );
  const packCount = resultCount(recognition.pack_count ?? result?.pack_count, recognition.packs);
  const pieces = [];
  if (title) pieces.push(uiTemplate`来源：${title}`);
  if (refs.length) pieces.push(uiTemplate`英雄：${refs.map((ref) => `${ref.name} (${ref.id})`).join("、")}`);
  pieces.push(uiTemplate`识别 ${skinCount} 个皮肤`);
  if (packCount) pieces.push(uiTemplate`${packCount} 个骨骼包`);
  return pieces.join(" · ") || result?.message || uiText("皮肤已添加，目录已重新扫描");
}

function importLibraryPath(result) {
  const recognition = recognitionData(result);
  return String(
    recognition.library_path
      ?? recognition.path
      ?? recognition.save_path
      ?? recognition.destination_path
      ?? result?.library_path
      ?? result?.path
      ?? result?.source?.library_path
      ?? result?.source?.path
      ?? "",
  ).trim();
}

function showImportResult(result) {
  const recognition = recognitionData(result);
  const refs = recognitionHeroes(result);
  const title = recognition.title || recognition.name || result?.source_name || result?.source?.name || uiText("皮肤已添加");
  const message = typeof result?.message === "string" && result.message.trim()
    ? result.message.trim()
    : uiText("已复制到皮肤管理库，并完成英雄识别。");
  const skinCount = resultCount(
    recognition.skin_count ?? recognition.skins_count ?? result?.skin_count ?? result?.imported_skins,
    recognition.skins,
  );
  const packCount = resultCount(recognition.pack_count ?? result?.pack_count, recognition.packs);
  const path = importLibraryPath(result);
  elements.importResultTitle.textContent = uiText("皮肤已添加");
  elements.importResultSourceName.textContent = uiTemplate`来源名称：${title}`;
  elements.importResultMessage.textContent = message;
  elements.importResultHeroCount.textContent = String(refs.length || resultCount(recognition.hero_count, null));
  elements.importResultSkinCount.textContent = String(skinCount);
  elements.importResultPackCount.textContent = String(packCount);
  elements.importResultPath.textContent = path || uiText("管理库路径未返回，请打开“管理皮肤库”查看");
  elements.importResultPath.title = path;
  elements.importResultHeroes.innerHTML = refs.length
    ? refs.map((ref) => `
      <div class="import-result-hero">
        <span class="result-hero-avatar">${escapeHtml(initials(ref.id))}</span>
        <span class="result-hero-copy"><strong>${escapeHtml(ref.name)}</strong><code>${escapeHtml(ref.id)}</code></span>
      </div>
    `).join("")
    : uiText('<div class="empty-list">没有返回英雄识别信息，请重新扫描查看。</div>');
  const firstHero = recognizedHeroId(result);
  importResultHero = firstHero;
  elements.jumpImportHeroBtn.disabled = !importResultHero || !appState?.heroes?.some((row) => heroId(row).toLocaleLowerCase() === importResultHero.toLocaleLowerCase());
  elements.importResultBackdrop.hidden = false;
}

function closeImportResult() {
  elements.importResultBackdrop.hidden = true;
}

function jumpToImportedHero() {
  const stateHero = appState?.heroes?.find((row) => heroId(row).toLocaleLowerCase() === importResultHero.toLocaleLowerCase());
  if (!stateHero) return;
  closeImportResult();
  selectHero(heroId(stateHero));
}

function librarySources() {
  return (Array.isArray(appState?.sources) ? appState.sources : [])
    .filter((source) => String(source?.kind || "").toLocaleLowerCase() === "library");
}

function sourcePath(source) {
  return String(source?.library_path ?? source?.path ?? source?.source_path ?? "").trim();
}

function sourceHeroes(source) {
  let values = source?.heroes ?? source?.hero_ids;
  if (values && !Array.isArray(values)) values = [values];
  if (!Array.isArray(values) || !values.length) {
    values = Array.isArray(source?.skins)
      ? source.skins.map((skin) => (skin && typeof skin === "object" ? skin.hero ?? skin.hero_id : skin))
      : [];
  }
  if (!Array.isArray(values) || !values.length) {
    values = Array.isArray(source?.skin_locations)
      ? source.skin_locations.map((skin) => (skin && typeof skin === "object" ? skin.hero ?? skin.hero_id : skin))
      : [];
  }
  if (!Array.isArray(values) || !values.length) {
    const sourceId = String(source?.id || "");
    values = (appState?.heroes || []).filter((row) => {
      const packs = appState?.packs?.[heroId(row)] || [];
      return packs.some((pack) => String(pack?.source_id || "") === sourceId);
    });
  }
  return normalizeHeroRefs(values);
}

function sourceHasHero(source, hero) {
  const wanted = String(hero || "").trim().toLocaleLowerCase();
  if (!wanted) return true;
  return sourceHeroes(source).some((ref) => ref.id.toLocaleLowerCase() === wanted);
}

function sourceSkinCount(source) {
  if (Array.isArray(source?.skins) && source.skins.length) return source.skins.length;
  const count = Number(source?.skin_count ?? source?.skins_count ?? 0);
  return Number.isFinite(count) && count >= 0 ? count : 0;
}

function sourcePackCount(source) {
  if (Array.isArray(source?.packs)) return source.packs.length;
  const count = Number(source?.pack_count ?? 0);
  if (Number.isFinite(count) && count >= 0 && count > 0) return count;
  const sourceId = String(source?.id || "");
  return (appState?.heroes || []).reduce((total, row) => {
    const packs = appState?.packs?.[heroId(row)] || [];
    return total + packs.filter((pack) => String(pack?.source_id || "") === sourceId).length;
  }, 0);
}

function renderLibrarySources() {
  const allSources = librarySources();
  const selectedHeroRow = appState?.heroes?.find((row) => heroId(row).toLocaleLowerCase() === String(selectedHero || "").toLocaleLowerCase());
  const heroLabel = selectedHeroRow ? heroDisplayName(selectedHeroRow, selectedHero) : (selectedHero ? heroDisplayName(selectedHero) : uiText("全部角色"));
  const sources = libraryShowAllSources || !selectedHero
    ? allSources
    : allSources.filter((source) => sourceHasHero(source, selectedHero));
  elements.libraryHeroContext.textContent = libraryShowAllSources ? uiTemplate`全部角色（当前：${heroLabel}）` : heroLabel;
  elements.libraryFilterBtn.textContent = libraryShowAllSources ? uiText("仅显示当前角色") : uiText("查看全部来源");
  elements.libraryFilterBtn.setAttribute("aria-pressed", libraryShowAllSources ? "true" : "false");
  elements.libraryPath.textContent = String(appState?.library_path || "").trim() || uiText("未返回管理库路径");
  elements.libraryPath.title = String(appState?.library_path || "");
  if (!sources.length) {
    const emptyTitle = allSources.length && !libraryShowAllSources ? uiTemplate`${heroLabel}暂无已导入来源` : uiText("管理库为空");
    const emptyHint = allSources.length && !libraryShowAllSources ? uiText("点击“查看全部来源”浏览其他角色的皮肤。") : uiText("点击“添加 Mod”导入一个或多个 Mod、英雄或皮肤文件夹。");
    elements.libraryList.innerHTML = `<div class="library-empty"><span class="empty-emblem-small" aria-hidden="true">✦</span><strong>${escapeHtml(emptyTitle)}</strong><span>${escapeHtml(emptyHint)}</span></div>`;
    return;
  }
  elements.libraryList.innerHTML = sources.map((source) => {
    const id = String(source?.id || "");
    const name = String(source?.name || source?.title || id || uiText("未命名来源"));
    const heroes = sourceHeroes(source);
    const heroLabel = heroes.length
      ? heroes.map((ref) => `${ref.name} (${ref.id})`).join("、")
      : uiText("未识别英雄");
    const path = sourcePath(source) || uiText("路径未返回");
    return uiTemplate`
      <article class="library-card" data-library-source="${escapeHtml(id)}">
        <div class="library-card-heading">
          <div class="library-card-title-wrap"><strong class="library-card-title" title="${escapeHtml(name)}">${escapeHtml(name)}</strong><code>${escapeHtml(id || uiText("无 ID"))}</code></div>
          <span class="library-kind">管理库</span>
        </div>
        <div class="library-card-heroes"><span>英雄</span><strong>${escapeHtml(heroLabel)}</strong></div>
        <div class="library-card-stats"><span>皮肤 ${sourceSkinCount(source)}</span><span>骨骼包 ${sourcePackCount(source)}</span><span>英雄 ${heroes.length || source?.hero_count || 0}</span></div>
        <div class="library-card-path" title="${escapeHtml(path)}">${escapeHtml(path)}</div>
        <div class="library-card-actions"><button class="button button-small button-subtle" type="button" data-rename-source="${escapeHtml(id)}" data-rename-name="${escapeHtml(name)}">重命名</button><button class="button button-small button-danger" type="button" data-remove-source="${escapeHtml(id)}" data-remove-name="${escapeHtml(name)}">移除来源</button></div>
      </article>
    `;
  }).join("");
  elements.libraryList.querySelectorAll("[data-remove-source]").forEach((button) => {
    button.addEventListener("click", () => removeLibrarySource(button.dataset.removeSource, button.dataset.removeName));
  });
  elements.libraryList.querySelectorAll("[data-rename-source]").forEach((button) => {
    button.addEventListener("click", () => renameLibrarySource(button.dataset.renameSource, button.dataset.renameName));
  });
}

function openLibraryDialog() {
  if (busy) return;
  renderLibrarySources();
  elements.libraryBackdrop.hidden = false;
}

function closeLibraryDialog() {
  elements.libraryBackdrop.hidden = true;
}

async function renameLibrarySource(sourceId, currentName) {
  if (!sourceId || busy) return;
  const entered = window.prompt(uiText("请输入皮肤包名称（同一来源包含多个英雄时会同步更新其卡片）："), currentName || sourceId);
  if (entered === null) return;
  const name = entered.trim();
  if (!name) {
    toast(uiText("来源名称不能为空"), "error");
    return;
  }
  const result = await runOperation(
    uiText("正在保存来源名称…"),
    "/api/rename-skin",
    { source_id: sourceId, name },
    uiText("皮肤包名称已更新"),
    uiText("正在保存名称并刷新皮肤库"),
  );
  if (result) renderLibrarySources();
}

async function removeLibrarySource(sourceId, sourceName) {
  if (!sourceId || busy) return;
  const label = sourceName || sourceId;
  if (!window.confirm(uiTemplate`确定移除“${label}”吗？\n\n这会删除皮肤管理库中的副本，但不会删除原始 Mod 文件。`)) return;
  const result = await runOperation(
    uiText("正在移除皮肤来源…"),
    "/api/remove-skin",
    { source_id: sourceId },
    uiText("皮肤来源已移除"),
    uiText("正在删除管理库副本并刷新识别结果"),
  );
  if (result) renderLibrarySources();
}

async function toggleContentSource() {
  if (!selectedContent || busy) return;
  const source = contentSources().find((item) => String(item?.id || "") === selectedContent);
  if (!source) return;
  const variant = contentVariantInfo(source);
  if (variant) {
    // A variant is a radio choice: the selected version cannot be cleared.
    // Selecting its sibling sends selected=true; the backend clears the rest
    // of the same variant_group in the fresh state it returns.
    if (!elements.contentEnabledToggle.checked) {
      elements.contentEnabledToggle.checked = true;
      return;
    }
    const result = await runOperation(
      uiTemplate`正在选择${variant.label}版本…`,
      "/api/select-content",
      { source_id: selectedContent, selected: true },
      uiTemplate`${variant.label}版本已选中`,
      uiText("正在保存内容包版本选择"),
    );
    if (!result) renderContentWorkspace();
    return;
  }
  const nextSelected = elements.contentEnabledToggle.checked;
  const result = await runOperation(
    nextSelected ? uiText("正在加入内容包…") : uiText("正在取消内容包…"),
    "/api/select-content",
    { source_id: selectedContent, selected: nextSelected },
    nextSelected ? uiText("内容包已加入下次构建") : uiText("内容包已从下次构建移除"),
    uiText("正在保存生成 Mod 配置"),
  );
  if (!result) {
    elements.contentEnabledToggle.checked = source.selected === true;
  }
}

async function renameContentSource() {
  const source = contentSources().find((item) => String(item?.id || "") === selectedContent);
  if (!source || busy) return;
  const entered = window.prompt(uiText("请输入内容包名称："), contentSourceName(source));
  if (entered === null) return;
  const name = entered.trim();
  if (!name) {
    toast(uiText("内容包名称不能为空"), "error");
    return;
  }
  await runOperation(
    uiText("正在重命名内容包…"),
    "/api/rename-content",
    { source_id: selectedContent, name },
    uiText("内容包名称已更新"),
    uiText("正在更新 project.xml 并刷新目录"),
  );
}

async function removeContentSource() {
  const source = contentSources().find((item) => String(item?.id || "") === selectedContent);
  if (!source || busy) return;
  const label = contentSourceName(source);
  if (!window.confirm(uiTemplate`确定移除“${label}”吗？\n\n内容会移入整合器的 .trash，可从磁盘恢复；原始下载位置不会被修改。`)) return;
  const removedId = selectedContent;
  const result = await runOperation(
    uiText("正在移除内容包…"),
    "/api/remove-content",
    { source_id: removedId },
    uiText("内容包已移入回收目录"),
    uiText("正在清理构建选择并刷新内容库"),
  );
  if (result && selectedContent === removedId) {
    selectedContent = "";
    selectedHero = appState?.heroes?.[0]?.hero || "";
    renderHeroes();
    renderWorkspace();
  }
}

async function importSkin() {
  const result = await runOperation(
    uiText("正在等待选择皮肤…"),
    "/api/import-skin",
    {},
    false,
    uiText("接下来会弹出文件夹选择窗口，请选择解压后的 Mod、英雄或皮肤文件夹"),
  );
  if (result) showImportResult(result);
}

function batchNestedResult(row) {
  if (!row || typeof row !== "object" || Array.isArray(row)) return {};
  for (const key of ["result", "import_result", "import", "data"]) {
    if (row[key] && typeof row[key] === "object" && !Array.isArray(row[key])) return row[key];
  }
  return {};
}

function batchValue(row, keys, fallback = "") {
  const nested = batchNestedResult(row);
  for (const candidate of [row, nested]) {
    if (!candidate || typeof candidate !== "object") continue;
    for (const key of keys) {
      const value = candidate[key];
      if (value !== undefined && value !== null && String(value).trim()) return value;
    }
  }
  return fallback;
}

function batchRowPayload(row) {
  const nested = batchNestedResult(row);
  return nested && Object.keys(nested).length ? { ...row, ...nested } : row;
}

function batchRowSucceeded(row, fallback = true) {
  if (!row || typeof row !== "object") return fallback;
  const nested = batchNestedResult(row);
  for (const candidate of [row, nested]) {
    if (!candidate || typeof candidate !== "object") continue;
    for (const key of ["ok", "success", "succeeded", "imported"]) {
      if (candidate[key] !== undefined && candidate[key] !== null) {
        const value = candidate[key];
        if (typeof value === "string") {
          const normalized = value.trim().toLocaleLowerCase();
          if (["false", "no", "0", "failed", "failure", "error"].includes(normalized)) return false;
          if (["true", "yes", "1", "ok", "success", "succeeded"].includes(normalized)) return true;
        }
        return Boolean(value);
      }
    }
    const status = String(candidate.status || candidate.state || "").toLocaleLowerCase();
    if (["failed", "failure", "error", "rejected", "skipped"].includes(status)) return false;
    if (["success", "succeeded", "ok", "imported", "complete", "completed"].includes(status)) return true;
    if (candidate.error) return false;
  }
  return fallback;
}

function batchImportRows(result) {
  if (!result || typeof result !== "object") return { successes: [], failures: [] };
  const rows = [];
  const addRows = (value, fallback) => {
    if (!Array.isArray(value)) return;
    value.forEach((row) => {
      if (row && typeof row === "object") rows.push({ row, fallback });
      else if (String(row || "").trim()) rows.push({ row: { source_path: String(row) }, fallback });
    });
  };
  const explicit = ["results", "items", "imports", "records", "entries"]
    .map((key) => result[key])
    .find(Array.isArray);
  if (explicit) {
    addRows(explicit, true);
  } else {
    ["successes", "successful", "imported", "completed"].forEach((key) => addRows(result[key], true));
    ["failures", "failed", "errors", "rejected"].forEach((key) => addRows(result[key], false));
  }
  if (!rows.length && (result.recognition || result.source || result.source_path || result.library_path)) {
    rows.push({ row: result, fallback: true });
  }
  return {
    successes: rows.filter(({ row, fallback }) => batchRowSucceeded(row, fallback)).map(({ row }) => row),
    failures: rows.filter(({ row, fallback }) => !batchRowSucceeded(row, fallback)).map(({ row }) => row),
  };
}

function batchSourcePath(row) {
  const source = batchValue(row, ["source", "original_path", "selected_path", "source_path", "input_path", "path"]);
  if (source && typeof source === "object") {
    return String(source.path ?? source.source_path ?? source.original_path ?? source.name ?? "").trim();
  }
  return String(source || "").trim();
}

function batchSavePath(row) {
  const payload = batchRowPayload(row);
  return importLibraryPath(payload) || String(batchValue(row, ["destination_path", "save_path", "library_path"]) || "").trim();
}

function batchTitle(row) {
  const payload = batchRowPayload(row);
  const recognition = recognitionData(payload);
  const sourcePath = batchSourcePath(row);
  const title = recognition.title || recognition.name || payload.source_name || payload.title || payload.name;
  if (title && String(title).trim()) return String(title).trim();
  return sourcePath.split(/[\\/]/).filter(Boolean).pop() || uiText("未命名来源");
}

function batchError(row) {
  const payload = batchRowPayload(row);
  return String(batchValue(row, ["error", "reason", "message"], payload.error || uiText("导入失败")) || uiText("导入失败")).trim();
}

function batchCounts(result, rows) {
  const success = rows.successes.length || Number(result?.success_count ?? result?.succeeded_count ?? 0) || 0;
  const failure = rows.failures.length || Number(result?.failure_count ?? result?.failed_count ?? 0) || 0;
  const total = Math.max(success + failure, Number(result?.total_count ?? result?.total ?? 0) || 0);
  return { success, failure, total };
}

function renderBatchImportItem(row, succeeded) {
  const payload = batchRowPayload(row);
  const refs = recognitionHeroes(payload);
  const sourcePath = batchSourcePath(row);
  const savePath = batchSavePath(row);
  const recognition = recognitionData(payload);
  const recognitionKind = String(recognition.kind || recognition.type || payload.kind || "").toLocaleLowerCase();
  const isContent = recognitionKind === "content" || Boolean(recognition.category || recognition.category_label);
  const contentSourceId = String(recognition.source_id || payload.source_id || payload.source?.id || "");
  const categoryLabel = String(recognition.category_label || payload.category_label || uiText("普通内容包"));
  const roots = Array.isArray(recognition.roots) ? recognition.roots : (Array.isArray(payload.roots) ? payload.roots : []);
  const fileCount = Number(recognition.file_count ?? payload.file_count ?? 0) || 0;
  const skinCount = resultCount(
    recognition.skin_count ?? recognition.skins_count ?? payload.skin_count ?? payload.imported_skins,
    recognition.skins,
  );
  const packCount = resultCount(recognition.pack_count ?? payload.pack_count, recognition.packs);
  const sourceLine = sourcePath
    ? uiTemplate`<div class="batch-import-result-source" title="${escapeHtml(sourcePath)}"><span>来源：</span>${escapeHtml(sourcePath)}</div>`
    : "";
  const heroLine = isContent
    ? uiTemplate`<div class="batch-import-result-heroes"><button class="batch-import-result-hero" type="button" data-batch-content="${escapeHtml(contentSourceId)}"${contentSourceId ? "" : " disabled"} title="定位到此内容包"><strong>${escapeHtml(categoryLabel)}</strong><code>${escapeHtml(contentSourceId || uiText("内容包"))}</code></button></div>`
    : refs.length
    ? `<div class="batch-import-result-heroes">${refs.map((ref) => {
      const known = appState?.heroes?.some((hero) => heroId(hero).toLocaleLowerCase() === ref.id.toLocaleLowerCase());
      return `<button class="batch-import-result-hero" type="button" data-batch-hero="${escapeHtml(ref.id)}"${known ? "" : " disabled"} title="${known ? uiText("定位到该英雄") : uiText("当前状态中未找到该英雄")}><strong>${escapeHtml(ref.name)}</strong><code>${escapeHtml(ref.id)}</code></button>`;
    }).join("")}</div>`
    : uiText('<div class="batch-import-result-heroes"><span class="batch-import-result-error"><span>英雄：</span>未返回识别信息</span></div>');
  const detailsLine = isContent
    ? uiTemplate`<div class="batch-import-result-source"><span>识别：</span>${escapeHtml(fileCount)} 个文件${roots.length ? ` · ${escapeHtml(roots.join(", "))}` : ""}</div>`
    : (skinCount || packCount)
    ? uiTemplate`<div class="batch-import-result-source"><span>识别：</span>${skinCount} 个皮肤${packCount ? uiTemplate` · ${packCount} 个骨骼包` : ""}</div>`
    : "";
  if (!succeeded) {
    return uiTemplate`
      <article class="batch-import-result-item is-failure">
        <div class="batch-import-result-heading"><strong class="batch-import-result-title" title="${escapeHtml(batchTitle(row))}">${escapeHtml(batchTitle(row))}</strong><span class="batch-import-result-status">失败</span></div>
        ${sourceLine}
        <div class="batch-import-result-error" title="${escapeHtml(batchError(row))}"><span>错误：</span>${escapeHtml(batchError(row))}</div>
      </article>
    `;
  }
  return uiTemplate`
    <article class="batch-import-result-item">
      <div class="batch-import-result-heading"><strong class="batch-import-result-title" title="${escapeHtml(batchTitle(row))}">${escapeHtml(batchTitle(row))}</strong><span class="batch-import-result-status">成功</span></div>
      ${sourceLine}
      ${heroLine}
      ${detailsLine}
      <div class="batch-import-result-path" title="${escapeHtml(savePath)}"><span>保存：</span>${escapeHtml(savePath || uiText("管理库路径未返回"))}</div>
    </article>
  `;
}

function showBatchImportResults(result) {
  const rows = batchImportRows(result);
  const counts = batchCounts(result, rows);
  elements.batchImportSuccessCount.textContent = String(counts.success);
  elements.batchImportFailureCount.textContent = String(counts.failure);
  elements.batchImportTotalCount.textContent = String(counts.total);
  elements.batchImportResultMessage.textContent = result?.message || uiTemplate`已处理 ${counts.total} 个来源，成功 ${counts.success} 个${counts.failure ? uiTemplate`，失败 ${counts.failure} 个` : ""}。`;
  const items = [
    ...rows.successes.map((row) => renderBatchImportItem(row, true)),
    ...rows.failures.map((row) => renderBatchImportItem(row, false)),
  ];
  elements.batchImportResultList.innerHTML = items.join("") || uiText('<div class="batch-import-result-empty">接口没有返回逐项结果，请打开“管理皮肤库”或重新扫描确认。</div>');
  elements.batchImportResultBackdrop.hidden = false;
}

function closeBatchImportResults() {
  elements.batchImportResultBackdrop.hidden = true;
}

async function importMods() {
  const result = await runOperation(
    uiText("正在等待选择 Mod…"),
    "/api/import-mods",
    {},
    false,
    uiText("在文件夹窗口选择要导入的一个或多个 Mod 文件夹"),
  );
  if (result) showBatchImportResults(result);
}

async function openStandaloneMotion(packId, slot) {
  const result = await runOperation(uiText("正在准备动画…"), "/api/animation-preview",
    { pack_id: packId, slot }, false, uiText("正在打开 Java 查看器"));
  if (result) toast(result.message, "success");
}

async function activatePack(packId) {
  selectedPack = packId;
  await runOperation(uiText("正在保存骨骼选择…"), "/api/select-pack", { hero: selectedHero, pack_id: packId }, uiText("选择已保存，请比对并应用"));
}

async function deactivateHero() {
  if (!selectedHero) return;
  await runOperation(uiText("正在保存停用选择…"), "/api/deselect-pack", { hero: selectedHero }, uiText("停用选择已保存，请比对并应用"));
}

async function openBuildDialog() {
  if (!appState) return;
  if (appState.game_running) {
    showError(uiText("检测到 Darkest Dungeon 正在运行。请完全退出游戏并重新扫描状态后再构建。"));
    return;
  }
  const result = await runOperation(uiText("正在比对所选 Mod…"), "/api/deployment-prepare", {}, false,
    uiText("正在准备文件并比对更改，完成后可查看并应用"));
  if (!result) return;
  deploymentPlanId = result.plan.id;
  elements.deploymentChanges.innerHTML = result.plan.entries.map((entry) => {
    const diff = entry.differences;
    const names = [[uiText("新增"), diff.added], [uiText("替换"), diff.changed], [uiText("移除旧文件"), diff.removed]];
    const details = names.map(([label, files]) => files.length
      ? `<h4>${label} · ${files.length}</h4><ul>${files.slice(0, 100).map((name) => `<li>${escapeHtml(name)}</li>`).join("")}</ul>${files.length > 100 ? uiTemplate`<p>另有 ${files.length - 100} 项，完整清单保存在操作记录中。</p>` : ""}`
      : "").join("");
    return uiTemplate`<details><summary>${escapeHtml(OFFICIAL_HERO_NAMES[entry.label] || entry.label)} · ${escapeHtml(entry.action)}<br><small>新增 ${diff.added.length} · 替换 ${diff.changed.length} · 移除 ${diff.removed.length} · 相同 ${diff.unchanged}</small></summary>${details || uiText("<p>文件内容相同</p>")}</details>`;
  }).join("");
  elements.summaryHeroCount.textContent = String(appState.stats.active);
  elements.summaryContentCount.textContent = String(appState.stats.content_selected ?? 0);
  elements.summaryBaseMods.textContent = `${appState.stats.base_mods_available ?? 0} / ${appState.stats.base_mods ?? 0}`;
  const baseWarnings = Array.isArray(appState.base_mods?.warnings) ? appState.base_mods.warnings : [];
  const missingBaseMods = Array.isArray(appState.base_mods?.missing) ? appState.base_mods.missing : [];
  const warningMessages = baseWarnings.map((item) => item?.message || String(item)).filter(Boolean);
  if (missingBaseMods.length) warningMessages.push(uiTemplate`缺少 ${missingBaseMods.length} 个基础 Mod，构建清单会记录但不会中断。`);
  elements.summaryBaseWarning.hidden = warningMessages.length === 0;
  elements.summaryBaseWarning.querySelector("span:last-child").textContent = warningMessages.join(" ");
  elements.summaryOutput.textContent = appState.output_path;
  elements.modalBackdrop.hidden = false;
}

function closeBuildDialog() {
  elements.modalBackdrop.hidden = true;
  if (deploymentPlanId) {
    const id = deploymentPlanId;
    deploymentPlanId = "";
    api("/api/deployment-cancel", { method: "POST", body: { id } }).catch((error) => showError(error.message));
  }
}

async function buildMod() {
  const id = deploymentPlanId;
  if (!id) return;
  deploymentPlanId = "";
  closeBuildDialog();
  await runOperation(uiText("正在应用所选 Mod…"), "/api/deployment-apply", { id }, uiText("所选 Mod 已应用"));
}

let environmentState;
function firstPreviewPack() {
  for (const hero of appState?.heroes || []) {
    const pack = visibleHeroPacks(hero.hero).find(p => p.motion_slots?.length);
    if (pack) return {hero:hero.hero, pack};
  }
  return null;
}

function environmentDetail(detail) {
  if (!englishUI) return detail;
  return String(detail || "").split(/(?<=。)\s*/).map(displayMessage).join(" ");
}

function displayEnvironment(report) {
  environmentState = report;
  const rows = [{label:uiText("游戏目录"), ok:report.game_ready,
    detail:report.game_root || uiText("请选择 Steam 安装目录中的 DarkestDungeon 文件夹。")}, ...report.checks];
  document.getElementById("environmentChecks").innerHTML = rows.map(row =>
    `<li><span class="check-status${row.ok ? "" : " missing"}">${row.ok ? uiText("✓ 可用") : uiText("待处理")}</span><div><strong>${escapeHtml(row.label)}</strong><small>${escapeHtml(row.detail === report.game_root ? row.detail : environmentDetail(row.detail))}</small></div></li>`
  ).join("");
  document.body.classList.toggle("needs-game", !report.game_ready);
  document.getElementById("chooseGame").hidden = report.game_ready;
  document.getElementById("installPreview").hidden = !report.preview_installable;
  const pack = firstPreviewPack();
  document.getElementById("firstPreview").hidden = !report.preview_ready || (!pack && !report.sample_available);
  document.getElementById("firstPreviewName").textContent = report.preview_ready
    ? (pack?.pack.title || (report.sample_available ? uiText("原版十字军 · A 槽") : uiText("未找到十字军 A 槽。请通过 Steam 验证游戏文件，或导入英雄皮肤。"))) : "";
}

document.getElementById("installPreview").addEventListener("click", async event => {
  const button = event.currentTarget;
  button.disabled = true;
  button.textContent = uiText("正在下载安装…");
  try {
    displayEnvironment(await api("/api/install-preview", {method:"POST", body:{}}));
    if (environmentState.preview_ready) await loadInitialState();
  } catch (error) { showError(error.message); }
  finally {
    button.disabled = false;
    button.textContent = uiText("一键安装动画依赖");
  }
});
document.getElementById("environmentRefresh").addEventListener("click", async event => {
  const button = event.currentTarget;
  button.disabled = true;
  try { displayEnvironment(await api("/api/environment")); }
  catch (error) { showError(error.message); }
  finally { button.disabled = false; }
});
document.getElementById("chooseGame").addEventListener("click", async event => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    await api("/api/choose-game", {method:"POST", body:{}});
    await loadInitialState();
  } catch (error) { showError(error.message); }
  finally { button.disabled = false; }
});
document.getElementById("firstPreview").addEventListener("click", () => {
  const first = firstPreviewPack();
  if (first) {
    selectHero(first.hero, first.pack.id);
  } else {
    motionPreview.select({id:"original:crusader", title:uiText("原版十字军"), motion_slots:["A"]},
      document.getElementById("firstPreviewPlayer"));
  }
});

async function loadInitialState() {
  if (!token) {
    showError(uiText("启动链接缺少安全令牌，请通过管理器启动器重新打开管理器。"));
    return;
  }
  setBusy(true, uiText("正在读取已安装 Mod…"), uiText("首次载入可能需要几秒"));
  try {
    const env = await api("/api/environment");
    if (!env.game_ready || (env.first_launch && !languageView)) utilityPage = "tools";
    displayEnvironment(env);
    if (env.game_ready) renderState(await api("/api/state"));
    else {
      renderWorkspace();
      setConnection(true, uiText("本地连接"));
      clearError();
    }
    displayEnvironment(env);
  } catch (error) {
    if (environmentState) { utilityPage = "tools"; renderWorkspace(); }
    showError(error.message);
  } finally {
    setBusy(false);
    if (appState) elements.openOutputBtn.disabled = !appState.output_exists;
  }
}

elements.heroSearch.addEventListener("input", () => {
  if (utilityPage === "tools") elements.heroList.closest("details").open = true;
  else if (selectedHero && !showGallery && !utilityPage) elements.browseHeroesBtn.click();
  else if (selectedContent && !utilityPage) browseContent();
  renderHeroes();
});
for (const [button, page] of [[elements.presetsPageBtn, "presets"], [elements.toolsPageBtn, "tools"]]) {
  button.addEventListener("click", () => {
    utilityPage = page;
    if (page === "tools" && environmentState) displayEnvironment(environmentState);
    renderWorkspace();
  });
}
elements.browseHeroesBtn.addEventListener("click", () => {
  utilityPage = "";
  showContentBrowser = false;
  showGallery = true;
  selectedContent = "";
  renderHeroes();
  renderWorkspace();
});
elements.heroGalleryGrid.addEventListener("click", (event) => {
  const button = event.target.closest("[data-gallery-hero]");
  if (button) selectHero(button.dataset.galleryHero);
});
elements.galleryFilters.addEventListener("click", (event) => {
  const button = event.target.closest("[data-gallery-filter]");
  if (button) { galleryFilter = button.dataset.galleryFilter; renderGallery(); }
});
elements.modHeroesToggle.addEventListener("click", async () => {
  const result = await runOperation(uiText("正在保存职业模式…"), "/api/mod-heroes/toggle", { enabled: appState?.mod_heroes?.enabled === false }, uiText("职业模式已保存，请比对并应用"));
  if (result) {
    showContentBrowser = false;
    showGallery = true;
    selectedHero = "";
    selectedContent = "";
    galleryFilter = appState.mod_heroes?.enabled === false ? "official" : "mod";
    renderHeroes();
    renderWorkspace();
  }
});
elements.modHeroPreset.addEventListener("change", () => runOperation(uiText("正在选择角色预设…"), "/api/mod-heroes/preset", { preset_id: elements.modHeroPreset.value }, uiText("预设已选择，请比对并应用")));
elements.saveModHeroPresetBtn.addEventListener("click", () => {
  const name = window.prompt(uiText("给这套Mod角色组合起个名字："), uiText("我的Mod角色组合"));
  if (name !== null) runOperation(uiText("正在保存角色预设…"), "/api/mod-heroes/save-preset", { name }, uiText("角色预设已保存"));
});
elements.clearSearchBtn.addEventListener("click", () => {
  elements.heroSearch.value = "";
  renderHeroes();
  elements.heroSearch.focus();
});
elements.dismissErrorBtn.addEventListener("click", clearError);
elements.importSkinBtn.addEventListener("click", importMods);
elements.manageLibraryBtn.addEventListener("click", openLibraryDialog);
elements.rescanBtn.addEventListener("click", () => runOperation(uiText("正在重新扫描 Mod…"), "/api/scan", {}, uiText("扫描完成")));
elements.deactivateBtn.addEventListener("click", deactivateHero);
elements.buildBtn.addEventListener("click", openBuildDialog);
elements.showDuplicatesToggle.addEventListener("change", () => {
  if (selectedContent && !contentSources().some((source) => source.id === selectedContent)) selectedContent = "";
  renderHeroes();
  renderWorkspace();
});
elements.recoverDeploymentBtn.addEventListener("click", () => runOperation(uiText("正在恢复中断操作…"), "/api/deployment-recover", {}, uiText("已恢复操作前的文件")));
elements.closeModalBtn.addEventListener("click", closeBuildDialog);
elements.cancelBuildBtn.addEventListener("click", closeBuildDialog);
elements.confirmBuildBtn.addEventListener("click", buildMod);
elements.modalBackdrop.addEventListener("click", (event) => {
  if (event.target === elements.modalBackdrop) closeBuildDialog();
});
elements.closeImportResultBtn.addEventListener("click", closeImportResult);
elements.closeImportResultActionBtn.addEventListener("click", closeImportResult);
elements.importResultBackdrop.addEventListener("click", (event) => {
  if (event.target === elements.importResultBackdrop) closeImportResult();
});
elements.jumpImportHeroBtn.addEventListener("click", jumpToImportedHero);
elements.closeBatchImportResultBtn.addEventListener("click", closeBatchImportResults);
elements.closeBatchImportResultActionBtn.addEventListener("click", closeBatchImportResults);
elements.batchImportManageLibraryBtn.addEventListener("click", () => {
  closeBatchImportResults();
});
elements.batchImportResultBackdrop.addEventListener("click", (event) => {
  if (event.target === elements.batchImportResultBackdrop) closeBatchImportResults();
});
elements.batchImportResultList.addEventListener("click", (event) => {
  const button = event.target.closest("[data-batch-hero], [data-batch-content]");
  if (!button || button.disabled) return;
  closeBatchImportResults();
  if (button.dataset.batchContent) selectContent(button.dataset.batchContent);
  else selectHero(button.dataset.batchHero || "");
});
elements.closeLibraryBtn.addEventListener("click", closeLibraryDialog);
elements.closeLibraryActionBtn.addEventListener("click", closeLibraryDialog);
elements.libraryFilterBtn.addEventListener("click", () => {
  libraryShowAllSources = !libraryShowAllSources;
  renderLibrarySources();
});
elements.libraryBackdrop.addEventListener("click", (event) => {
  if (event.target === elements.libraryBackdrop) closeLibraryDialog();
});
elements.contentEnabledToggle.addEventListener("change", toggleContentSource);
elements.browseContentBtn.addEventListener("click", browseContent);
elements.backToContentBtn.addEventListener("click", browseContent);
elements.contentFilter.addEventListener("change", renderContentBrowser);
elements.contentCategoryFilters.addEventListener("click", (event) => {
  const button = event.target.closest("[data-content-category]");
  if (button) { contentCategoryFilter = button.dataset.contentCategory; renderContentBrowser(); }
});
elements.contentBrowserGrid.addEventListener("click", (event) => {
  const button = event.target.closest("[data-content-source]");
  if (button) selectContent(button.dataset.contentSource);
});
elements.contentBrowserGrid.addEventListener("change", async (event) => {
  const control = event.target.closest("[data-content-toggle]");
  if (!control || control.disabled || busy) return;
  await runOperation(uiText("正在保存内容选择…"), "/api/select-content", { source_id: control.dataset.contentToggle, selected: control.checked }, uiText("选择已保存，请比对并应用"));
  renderWorkspace();
});
elements.contentRelatedHeroes.addEventListener("click", (event) => {
  const button = event.target.closest("[data-related-hero]");
  if (button) selectHero(button.dataset.relatedHero);
});
elements.renameContentBtn.addEventListener("click", renameContentSource);
elements.removeContentBtn.addEventListener("click", removeContentSource);
elements.openOutputBtn.addEventListener("click", () => runOperation(uiText("正在打开输出目录…"), "/api/open-output", {}, uiText("已打开输出目录")));
elements.quitBtn.addEventListener("click", async () => {
  if (!window.confirm(uiText("退出本地皮肤管理器？当前配置已经保存在磁盘中。"))) return;
  try {
    const result = await api("/api/quit", { method: "POST", body: {} });
    document.body.innerHTML = uiTemplate`<main class="shutdown-screen"><div><h1>管理器已退出</h1><p>${escapeHtml(result.message)}</p></div></main>`;
  } catch (error) {
    showError(error.message);
  }
});
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  if (!elements.modalBackdrop.hidden) closeBuildDialog();
  else if (!elements.importResultBackdrop.hidden) closeImportResult();
  else if (!elements.batchImportResultBackdrop.hidden) closeBatchImportResults();
  else if (!elements.libraryBackdrop.hidden) closeLibraryDialog();
});

languageSwitch.addEventListener("click", () => {
  if (busy) return;
  const locale = englishUI ? "zh" : "en";
  document.cookie = `dd_workshop_lang=${locale}; Path=/; Max-Age=31536000; SameSite=Strict`;
  history.replaceState({languageView: {utilityPage, showGallery, showContentBrowser, selectedHero,
    selectedPack, selectedContent, galleryFilter, contentCategoryFilter, filter: elements.contentFilter.value,
    query: elements.heroSearch.value, duplicates: elements.showDuplicatesToggle.checked,
    motionSlot: document.getElementById("motionSlot").value, motionAction: document.getElementById("motionAction").value}}, "");
  location.reload();
});

if (languageView) {
  ({utilityPage, showGallery, showContentBrowser, selectedHero, selectedPack, selectedContent,
    galleryFilter, contentCategoryFilter} = languageView);
  elements.heroSearch.value = languageView.query;
  elements.contentFilter.value = languageView.filter;
  elements.showDuplicatesToggle.checked = languageView.duplicates;
}
loadInitialState();
