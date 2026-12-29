"use strict";

const state = {
  tab: "unread",
  uid: "",
  category: "全部",
  query: "",
  channelFilter: "",
  viewMode: localStorage.getItem("bv_view_mode") || "grid",
  theme: localStorage.getItem("bv_theme") || "dark",
  limit: 120,
  offset: 0,
  total: 0,
  videos: [],
  channels: [],
  summary: null,
  refreshStatus: null,
  pollTimer: null,
  searchTimer: null,
  knownUnreadBvids: null,
  lastKnownFullRefreshAt: 0,
};

const els = {
  summaryPill: document.getElementById("summaryPill"),
  searchInput: document.getElementById("searchInput"),
  searchClearBtn: document.getElementById("searchClearBtn"),
  refreshBtn: document.getElementById("refreshBtn"),
  openAllUnreadBtn: document.getElementById("openAllUnreadBtn"),
  markAllReadBtn: document.getElementById("markAllReadBtn"),
  viewModeBtn: document.getElementById("viewModeBtn"),
  manageBtn: document.getElementById("manageBtn"),
  settingsBtn: document.getElementById("settingsBtn"),
  themeBtn: document.getElementById("themeBtn"),
  logoutBtn: document.getElementById("logoutBtn"),
  loginOverlay: document.getElementById("loginOverlay"),
  loginForm: document.getElementById("loginForm"),
  loginPasswordInput: document.getElementById("loginPasswordInput"),
  loginError: document.getElementById("loginError"),
  loginSubmitBtn: document.getElementById("loginSubmitBtn"),
  refreshBar: document.getElementById("refreshBar"),
  refreshStatusText: document.getElementById("refreshStatusText"),
  refreshProgressNum: document.getElementById("refreshProgressNum"),
  refreshProgressFill: document.getElementById("refreshProgressFill"),
  navViews: document.getElementById("navViews"),
  badgeUnread: document.getElementById("badgeUnread"),
  badge24h: document.getElementById("badge24h"),
  badge72h: document.getElementById("badge72h"),
  badgeStarred: document.getElementById("badgeStarred"),
  badgeAll: document.getElementById("badgeAll"),
  categoryChips: document.getElementById("categoryChips"),
  channelCountLabel: document.getElementById("channelCountLabel"),
  channelsToggleBtn: document.getElementById("channelsToggleBtn"),
  channelsSection: document.querySelector(".channels-section"),
  channelFilterInput: document.getElementById("channelFilterInput"),
  channelList: document.getElementById("channelList"),
  channelBanner: document.getElementById("channelBanner"),
  feedTitle: document.getElementById("feedTitle"),
  feedMeta: document.getElementById("feedMeta"),
  videoContainer: document.getElementById("videoContainer"),
  emptyState: document.getElementById("emptyState"),
  emptyTitle: document.getElementById("emptyTitle"),
  emptyDesc: document.getElementById("emptyDesc"),
  loadMoreWrap: document.getElementById("loadMoreWrap"),
  loadMoreBtn: document.getElementById("loadMoreBtn"),
  manageModal: document.getElementById("manageModal"),
  importText: document.getElementById("importText"),
  importCategory: document.getElementById("importCategory"),
  doImportBtn: document.getElementById("doImportBtn"),
  bookmarkFileInput: document.getElementById("bookmarkFileInput"),
  syncListFileBtn: document.getElementById("syncListFileBtn"),
  manageSearchInput: document.getElementById("manageSearchInput"),
  onlyErrorCheck: document.getElementById("onlyErrorCheck"),
  manageTableWrap: document.getElementById("manageTableWrap"),
  settingsModal: document.getElementById("settingsModal"),
  settingAutoMarkRead: document.getElementById("settingAutoMarkRead"),
  settingAutoRefresh: document.getElementById("settingAutoRefresh"),
  settingAutoWindowEnabled: document.getElementById("settingAutoWindowEnabled"),
  settingAutoWindowRange: document.getElementById("settingAutoWindowRange"),
  settingAutoStart: document.getElementById("settingAutoStart"),
  settingAutoEnd: document.getElementById("settingAutoEnd"),
  settingInitialHours: document.getElementById("settingInitialHours"),
  settingDingtalkEnabled: document.getElementById("settingDingtalkEnabled"),
  settingDingtalkFields: document.getElementById("settingDingtalkFields"),
  settingDingtalkWebhook: document.getElementById("settingDingtalkWebhook"),
  settingDingtalkSecret: document.getElementById("settingDingtalkSecret"),
  testDingtalkBtn: document.getElementById("testDingtalkBtn"),
  settingBrowserNotify: document.getElementById("settingBrowserNotify"),
  browserNotifyPermText: document.getElementById("browserNotifyPermText"),
  testBrowserNotifyBtn: document.getElementById("testBrowserNotifyBtn"),
  appVersionText: document.getElementById("appVersionText"),
  saveSettingsBtn: document.getElementById("saveSettingsBtn"),
  toast: document.getElementById("toast"),
};

function esc(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function showToast(msg) {
  els.toast.textContent = msg;
  els.toast.classList.remove("hidden");
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => els.toast.classList.add("hidden"), 2600);
}

async function api(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await res.json();
  if (res.status === 401 && data.auth_required) {
    showLoginOverlay();
    throw new Error(data.error || "请先登录");
  }
  if (!res.ok) {
    throw new Error(data.error || `请求失败 (${res.status})`);
  }
  return data;
}

function showLoginOverlay(msg = "") {
  stopPollingRefresh();
  els.loginOverlay.classList.remove("hidden");
  if (msg) {
    els.loginError.textContent = msg;
    els.loginError.classList.remove("hidden");
  } else {
    els.loginError.classList.add("hidden");
  }
  setTimeout(() => els.loginPasswordInput.focus(), 50);
}

function hideLoginOverlay() {
  els.loginOverlay.classList.add("hidden");
  els.loginError.classList.add("hidden");
  els.loginPasswordInput.value = "";
}

function formatDuration(seconds) {
  const sec = Math.max(0, Number(seconds) || 0);
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = sec % 60;
  const pad = (n) => String(n).padStart(2, "0");
  return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`;
}

function formatCount(num) {
  const n = Number(num) || 0;
  if (n >= 100000000) return `${(n / 100000000).toFixed(1)}亿`;
  if (n >= 10000) return `${(n / 10000).toFixed(1)}万`;
  return String(n);
}

function formatTimeAgo(ts) {
  if (!ts) return "未同步";
  const now = Math.floor(Date.now() / 1000);
  const diff = now - ts;
  if (diff < 60) return "刚刚";
  if (diff < 3600) return `${Math.floor(diff / 60)}分钟前`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}小时前`;
  if (diff < 86400 * 7) return `${Math.floor(diff / 86400)}天前`;
  const d = new Date(ts * 1000);
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const dd = String(d.getDate()).padStart(2, "0");
  return `${d.getFullYear()}-${mm}-${dd}`;
}

function formatExactTime(ts) {
  if (!ts) return "";
  return new Date(ts * 1000).toLocaleString("zh-CN", { hour12: false });
}

function formatPreciseDuration(totalSeconds, compact = false) {
  const sec = Math.max(0, Math.floor(totalSeconds));
  const days = Math.floor(sec / 86400);
  const hours = Math.floor((sec % 86400) / 3600);
  const mins = Math.floor((sec % 3600) / 60);
  if (compact) {
    if (days > 0) return `${days}天${hours}时${mins}分`;
    if (hours > 0) return `${hours}时${mins}分`;
    if (mins > 0) return `${mins}分`;
    return "<1分";
  }
  if (days > 0) return `${days}天${hours}小时${mins}分钟`;
  if (hours > 0) return `${hours}小时${mins}分钟`;
  if (mins > 0) return `${mins}分钟`;
  return "不到1分钟";
}

function formatPreciseAgo(ts, compact = false) {
  if (!ts) return compact ? "未检查" : "尚未全量检查";
  const diff = Math.max(0, Math.floor(Date.now() / 1000) - ts);
  if (diff < 60) return compact ? "上次刚刚" : "上次全量检查 刚刚";
  return compact
    ? `上次${formatPreciseDuration(diff, true)}前`
    : `上次全量检查 ${formatPreciseDuration(diff, false)}前`;
}

function formatClockHHMM(ts) {
  const d = new Date(ts * 1000);
  const hh = String(d.getHours()).padStart(2, "0");
  const mm = String(d.getMinutes()).padStart(2, "0");
  return `${hh}:${mm}`;
}

function renderSummaryPill() {
  const summary = state.summary;
  if (!summary) return;
  const lastFull = Number(summary.settings?.last_full_refresh_at || 0);
  const autoMin = Number(summary.settings?.auto_refresh_minutes || 0);
  const shortParts = [
    `${summary.enabled_channels}频道`,
    `${summary.unread_count}未读`,
    formatPreciseAgo(lastFull, true),
  ];
  const fullParts = [
    `${summary.enabled_channels} 频道`,
    `${summary.unread_count} 未读`,
    formatPreciseAgo(lastFull, false),
  ];

  if (autoMin > 0) {
    const nextAt = Number(summary.next_auto_refresh_at || 0);
    const isSleeping = Boolean(summary.auto_refresh_sleeping);
    if (summary.refresh?.is_running) {
      shortParts.push("更新中");
      fullParts.push("正在自动/手动更新");
    } else if (isSleeping && nextAt > 0) {
      const targetHHMM = formatClockHHMM(nextAt);
      shortParts.push(`休眠至${targetHHMM}`);
      fullParts.push(`夜间休眠中，将于 ${targetHHMM} 恢复自动更新`);
    } else if (lastFull <= 0 || nextAt <= 0) {
      shortParts.push("即将更新");
      fullParts.push("即将自动更新");
    } else {
      const remain = nextAt - Math.floor(Date.now() / 1000);
      if (remain <= 0) {
        shortParts.push("即将更新");
        fullParts.push("即将自动更新");
      } else {
        shortParts.push(`${formatPreciseDuration(remain, true)}后更新`);
        fullParts.push(`${formatPreciseDuration(remain, false)}后自动更新`);
      }
    }
  }

  els.summaryPill.textContent = shortParts.join(" · ");
  els.summaryPill.title = fullParts.join(" · ");
}

function syncSearchClearButton() {
  els.searchClearBtn.classList.toggle("has-text", els.searchInput.value.length > 0);
}

function applyTheme() {
  document.body.classList.toggle("light", state.theme === "light");
  els.themeBtn.textContent = state.theme === "light" ? "深色" : "浅色";
}

function applyViewModeButton() {
  els.viewModeBtn.textContent = state.viewMode === "grid" ? "列表视图" : "卡片视图";
}

async function loadState() {
  const summary = await api("/api/state");
  state.summary = summary;
  els.badgeUnread.textContent = summary.unread_count;
  els.badge24h.textContent = summary.count_24h;
  els.badge72h.textContent = summary.count_72h;
  els.badgeStarred.textContent = summary.starred_count;
  els.badgeAll.textContent = summary.total_videos;

  renderSummaryPill();
  renderCategories(summary.categories || []);
  updateRefreshBar(summary.refresh);
}

async function loadChannels() {
  const data = await api("/api/channels");
  state.channels = data.items || [];
  renderChannelList();
  renderChannelBanner();
  if (!els.manageModal.classList.contains("hidden")) {
    renderManageTable();
  }
}

async function loadVideos(append = false) {
  if (!append) {
    state.offset = 0;
  }
  const params = new URLSearchParams({
    tab: state.tab,
    limit: String(state.limit),
    offset: String(state.offset),
  });
  if (state.uid) params.set("uid", state.uid);
  if (state.category && state.category !== "全部") params.set("category", state.category);
  if (state.query.trim()) params.set("q", state.query.trim());

  const data = await api(`/api/videos?${params.toString()}`);
  state.total = data.total || 0;
  if (append) {
    state.videos = state.videos.concat(data.items || []);
  } else {
    state.videos = data.items || [];
  }
  renderVideos();
}

function renderCategories(categories) {
  const chips = [{ category: "全部", unread_count: state.summary?.unread_count || 0 }, ...categories];
  els.categoryChips.innerHTML = chips
    .map((cat) => {
      const active = state.category === cat.category ? "active" : "";
      return `<button class="chip ${active}" data-cat="${esc(cat.category)}">${esc(cat.category)}${
        cat.unread_count ? ` (${cat.unread_count})` : ""
      }</button>`;
    })
    .join("");
}

function renderChannelList() {
  const q = state.channelFilter.trim().toLowerCase();
  const filtered = state.channels.filter((ch) => {
    if (!ch.enabled) return false;
    if (state.category !== "全部" && ch.category !== state.category) return false;
    if (!q) return true;
    return (
      ch.name.toLowerCase().includes(q) ||
      ch.uid.includes(q) ||
      ch.category.toLowerCase().includes(q)
    );
  });

  els.channelCountLabel.textContent = `${filtered.length}`;
  els.channelList.innerHTML = filtered
    .map((ch) => {
      const active = state.uid === ch.uid ? "active" : "";
      const avatar = ch.face
        ? `<img class="channel-avatar" src="${esc(ch.face)}" alt="" loading="lazy" />`
        : `<div class="channel-avatar"></div>`;
      const unread = ch.unread_count > 0 ? `<span class="unread-dot">${ch.unread_count}</span>` : "";
      const errDot = ch.last_error ? `<span class="error-dot" title="${esc(ch.last_error)}"></span>` : "";
      const sub = ch.last_video_ctime ? `更新于 ${formatTimeAgo(ch.last_video_ctime)}` : "待检查";
      return `
        <div class="channel-row ${active}" data-uid="${esc(ch.uid)}">
          ${avatar}
          <div class="channel-info">
            <div class="channel-name">${ch.pinned ? "📌 " : ""}${esc(ch.name || `UID ${ch.uid}`)}</div>
            <div class="channel-sub">${esc(sub)}</div>
          </div>
          ${errDot}
          ${unread}
        </div>
      `;
    })
    .join("");
}

function renderChannelBanner() {
  if (!state.uid) {
    els.channelBanner.classList.add("hidden");
    return;
  }
  const ch = state.channels.find((c) => c.uid === state.uid);
  if (!ch) {
    els.channelBanner.classList.add("hidden");
    return;
  }
  els.channelBanner.classList.remove("hidden");
  els.channelBanner.innerHTML = `
    <div class="channel-banner-left">
      <img class="channel-banner-avatar" src="${esc(ch.face)}" alt="" />
      <div>
        <div class="channel-banner-title">${esc(ch.name)} <span class="muted" style="font-size:12px">UID ${esc(ch.uid)} · 粉丝 ${formatCount(ch.fans)}</span></div>
        <div class="channel-banner-sign">${esc(ch.sign || ch.last_error || "暂无签名")}</div>
      </div>
    </div>
    <div class="channel-banner-actions">
      <a class="btn btn-ghost btn-sm" href="https://space.bilibili.com/${esc(ch.uid)}/upload/video" target="_blank" rel="noopener">打开主页</a>
      <button class="btn btn-ghost btn-sm" data-banner-action="refresh" data-uid="${esc(ch.uid)}">刷新此频道</button>
      <button class="btn btn-ghost btn-sm" data-banner-action="read" data-uid="${esc(ch.uid)}">标为已读</button>
      <button class="btn btn-ghost btn-sm" data-banner-action="pin" data-uid="${esc(ch.uid)}">${ch.pinned ? "取消置顶" : "置顶"}</button>
      <button class="btn btn-ghost btn-sm" data-banner-action="clear">返回全部</button>
    </div>
  `;
}

function renderVideos() {
  const tabLabels = {
    unread: "未读更新",
    "24h": "24 小时内更新",
    "72h": "72 小时内更新",
    starred: "稍后再看",
    all: "全部缓存视频",
  };
  const ch = state.uid ? state.channels.find((c) => c.uid === state.uid) : null;
  const titleParts = [tabLabels[state.tab] || "视频列表"];
  if (state.category !== "全部") titleParts.push(state.category);
  if (ch) titleParts.push(ch.name);
  els.feedTitle.textContent = titleParts.join(" · ");
  els.feedMeta.textContent = `共 ${state.total} 条`;

  if (state.videos.length === 0) {
    els.videoContainer.innerHTML = "";
    els.emptyState.classList.remove("hidden");
    els.loadMoreWrap.classList.add("hidden");
    if (state.summary?.total_videos === 0) {
      els.emptyTitle.textContent = "还没有拉取视频缓存";
      els.emptyDesc.textContent = "点击右上角「检查更新」，开始获取所有频道的最新投稿";
    } else if (state.tab === "unread") {
      els.emptyTitle.textContent = "太棒了，当前没有未读视频！";
      els.emptyDesc.textContent = "你可以切换「24小时内」查看最近动态，或点击「检查更新」";
    } else {
      els.emptyTitle.textContent = "没有匹配的视频";
      els.emptyDesc.textContent = "尝试清空搜索词或切换筛选条件";
    }
    return;
  }

  els.emptyState.classList.add("hidden");
  els.videoContainer.className = state.viewMode === "grid" ? "video-grid" : "video-list";
  els.videoContainer.innerHTML = state.videos.map((v) => (state.viewMode === "grid" ? renderCard(v) : renderRow(v))).join("");

  const hasMore = state.videos.length < state.total;
  els.loadMoreWrap.classList.toggle("hidden", !hasMore);
}

function renderCard(v) {
  const url = `https://www.bilibili.com/video/${esc(v.bvid)}`;
  const readCls = v.is_read ? "is-read" : "";
  const badge = v.is_ugcpay
    ? `<span class="tag-badge">充电专属</span>`
    : v.is_cooperation
    ? `<span class="tag-badge">联合投稿</span>`
    : "";
  const starCls = v.is_starred ? "active-star" : "";
  return `
    <article class="video-card ${readCls}" data-bvid="${esc(v.bvid)}">
      <a class="cover-link" href="${url}" target="_blank" rel="noopener" data-open-bvid="${esc(v.bvid)}">
        <img class="cover-img" src="${esc(v.cover)}" alt="" loading="lazy" />
        ${badge}
        <span class="duration-badge">${formatDuration(v.duration)}</span>
      </a>
      <div class="card-body">
        <a class="video-title" href="${url}" target="_blank" rel="noopener" data-open-bvid="${esc(v.bvid)}" title="${esc(v.title)}">${esc(v.title)}</a>
        <div class="card-meta-row">
          <span class="up-link" data-filter-uid="${esc(v.uid)}" title="只看 ${esc(v.channel_name)}">
            ${v.channel_face ? `<img class="up-mini-avatar" src="${esc(v.channel_face)}" alt="" loading="lazy" />` : ""}
            <span class="up-mini-name">${esc(v.channel_name)}</span>
          </span>
          <span title="${esc(formatExactTime(v.ctime))}">${formatTimeAgo(v.ctime)}</span>
        </div>
        <div class="card-footer">
          <span>▶ ${formatCount(v.play)} · ${esc(v.tname || "视频")}</span>
          <div class="card-actions">
            <button class="icon-btn ${starCls}" data-star-bvid="${esc(v.bvid)}" title="稍后再看">${v.is_starred ? "★" : "☆"}</button>
            <button class="icon-btn" data-toggle-read="${esc(v.bvid)}" data-next-read="${v.is_read ? 0 : 1}" title="${v.is_read ? "标为未读" : "标为已读"}">${v.is_read ? "↺ 未读" : "✓ 已读"}</button>
          </div>
        </div>
      </div>
    </article>
  `;
}

function renderRow(v) {
  const url = `https://www.bilibili.com/video/${esc(v.bvid)}`;
  const readCls = v.is_read ? "is-read" : "";
  const starCls = v.is_starred ? "active-star" : "";
  return `
    <article class="video-row ${readCls}" data-bvid="${esc(v.bvid)}">
      <a class="cover-link" href="${url}" target="_blank" rel="noopener" data-open-bvid="${esc(v.bvid)}">
        <img class="cover-img" src="${esc(v.cover)}" alt="" loading="lazy" />
        <span class="duration-badge">${formatDuration(v.duration)}</span>
      </a>
      <div class="row-info">
        <a class="row-title" href="${url}" target="_blank" rel="noopener" data-open-bvid="${esc(v.bvid)}" title="${esc(v.title)}">${esc(v.title)}</a>
        <div class="row-sub">
          <span class="up-link" data-filter-uid="${esc(v.uid)}">${esc(v.channel_name)}</span>
          <span title="${esc(formatExactTime(v.ctime))}">${formatTimeAgo(v.ctime)}</span>
          <span>▶ ${formatCount(v.play)}</span>
          <span>${esc(v.tname || "")}</span>
        </div>
      </div>
      <div class="card-actions">
        <button class="icon-btn ${starCls}" data-star-bvid="${esc(v.bvid)}" title="稍后再看">${v.is_starred ? "★" : "☆"}</button>
        <button class="icon-btn" data-toggle-read="${esc(v.bvid)}" data-next-read="${v.is_read ? 0 : 1}">${v.is_read ? "标未读" : "标已读"}</button>
      </div>
    </article>
  `;
}

function updateRefreshBar(status) {
  if (!status) return;
  state.refreshStatus = status;
  if (state.summary) {
    state.summary.refresh = status;
  }
  if (status.is_running) {
    els.refreshBar.classList.remove("hidden");
    els.refreshBtn.textContent = "停止检查";
    els.refreshBtn.classList.remove("btn-primary");
    els.refreshBtn.classList.add("btn-danger");
    const pct = status.total > 0 ? Math.round((status.done / status.total) * 100) : 0;
    els.refreshStatusText.textContent = `正在检查：${status.current_name || "..."} · 新增未读 ${status.new_videos} 条${
      status.failed ? ` · 失败 ${status.failed}` : ""
    }`;
    els.refreshProgressNum.textContent = `${status.done}/${status.total} (${pct}%)`;
    els.refreshProgressFill.style.width = `${pct}%`;
    startPollingRefresh();
  } else {
    els.refreshBar.classList.add("hidden");
    els.refreshBtn.textContent = "检查更新";
    els.refreshBtn.classList.add("btn-primary");
    els.refreshBtn.classList.remove("btn-danger");
    stopPollingRefresh();
  }
}

function startPollingRefresh() {
  if (state.pollTimer) return;
  state.pollTimer = setInterval(async () => {
    try {
      const status = await api("/api/refresh/status");
      updateRefreshBar(status);
      if (!status.is_running) {
        await refreshAllViews();
        const msg = `检查完成：成功 ${status.success} 个，新增 ${status.new_videos} 条未读${
          status.failed ? `，失败 ${status.failed} 个` : ""
        }`;
        showToast(msg);
      }
    } catch {
      stopPollingRefresh();
    }
  }, 1200);
}

function stopPollingRefresh() {
  if (state.pollTimer) {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
}

async function refreshAllViews() {
  await Promise.all([loadState(), loadChannels(), loadVideos(false)]);
}

async function markRead(payload) {
  await api("/api/videos/read", {
    method: "POST",
    body: JSON.stringify(payload),
  });
  await refreshAllViews();
}

function renderManageTable() {
  const q = els.manageSearchInput.value.trim().toLowerCase();
  const onlyErr = els.onlyErrorCheck.checked;
  const rows = state.channels.filter((ch) => {
    if (onlyErr && !ch.last_error) return false;
    if (!q) return true;
    return ch.name.toLowerCase().includes(q) || ch.uid.includes(q);
  });

  els.manageTableWrap.innerHTML = `
    <table class="manage-table">
      <thead>
        <tr>
          <th>UP 主</th>
          <th>分组</th>
          <th>未读 / 状态</th>
          <th>操作</th>
        </tr>
      </thead>
      <tbody>
        ${rows
          .map(
            (ch) => `
          <tr>
            <td>
              <div><strong>${esc(ch.name)}</strong></div>
              <div class="muted" style="font-size:11px">UID ${esc(ch.uid)}</div>
            </td>
            <td>
              <input class="cat-input" data-cat-uid="${esc(ch.uid)}" value="${esc(ch.category)}" />
            </td>
            <td>
              <div>未读 ${ch.unread_count} · 缓存 ${ch.video_count}</div>
              ${ch.last_error ? `<div style="color:var(--danger);font-size:11px">${esc(ch.last_error)}</div>` : ""}
            </td>
            <td>
              <div style="display:flex;gap:5px;flex-wrap:wrap">
                <button class="btn btn-ghost btn-sm" data-m-action="toggle" data-uid="${esc(ch.uid)}" data-enabled="${ch.enabled ? 0 : 1}">${
              ch.enabled ? "停用" : "启用"
            }</button>
                <button class="btn btn-ghost btn-sm" data-m-action="delete" data-uid="${esc(ch.uid)}">删除</button>
              </div>
            </td>
          </tr>
        `
          )
          .join("")}
      </tbody>
    </table>
  `;
}

// Event Listeners
els.refreshBtn.addEventListener("click", async () => {
  const status = state.refreshStatus || state.summary?.refresh;
  if (status?.is_running) {
    await api("/api/refresh/stop", { method: "POST", body: "{}" });
    showToast("正在停止刷新...");
    return;
  }
  const res = await api("/api/refresh", { method: "POST", body: JSON.stringify({ mode: "all" }) });
  if (res.started) {
    updateRefreshBar(res.status);
    showToast("开始检查频道更新...");
  } else {
    showToast(res.reason || "无法启动刷新");
  }
});

els.openAllUnreadBtn.addEventListener("click", async () => {
  const unreadVideos = state.videos.filter((v) => !v.is_read);
  if (unreadVideos.length === 0) {
    const hasUnreadElsewhere = (state.summary?.unread_count || 0) > 0;
    showToast(
      hasUnreadElsewhere
        ? "当前视图没有未读视频，请先切换到左侧「未读更新」"
        : "当前没有未读视频"
    );
    return;
  }

  // Require a second click within 5s when opening more than 20 tabs at once,
  // while keeping window.open directly inside a synchronous click handler.
  if (unreadVideos.length > 20 && els.openAllUnreadBtn.dataset.armed !== "1") {
    els.openAllUnreadBtn.dataset.armed = "1";
    els.openAllUnreadBtn.textContent = `确认打开 ${unreadVideos.length} 个？`;
    els.openAllUnreadBtn.classList.add("btn-danger");
    els.openAllUnreadBtn.classList.remove("btn-ghost");
    clearTimeout(els.openAllUnreadBtn._armTimer);
    els.openAllUnreadBtn._armTimer = setTimeout(() => {
      els.openAllUnreadBtn.dataset.armed = "";
      els.openAllUnreadBtn.textContent = "打开全部未读";
      els.openAllUnreadBtn.classList.remove("btn-danger");
      els.openAllUnreadBtn.classList.add("btn-ghost");
    }, 5000);
    return;
  }

  clearTimeout(els.openAllUnreadBtn._armTimer);
  els.openAllUnreadBtn.dataset.armed = "";
  els.openAllUnreadBtn.textContent = "打开全部未读";
  els.openAllUnreadBtn.classList.remove("btn-danger");
  els.openAllUnreadBtn.classList.add("btn-ghost");

  const openedBvids = [];
  let blocked = 0;
  for (const v of unreadVideos) {
    const url = `https://www.bilibili.com/video/${encodeURIComponent(v.bvid)}`;
    const win = window.open(url, "_blank");
    if (win) {
      try {
        win.opener = null;
      } catch {
        // Ignore cross-origin opener restriction.
      }
      openedBvids.push(v.bvid);
    } else {
      blocked += 1;
    }
  }

  if (openedBvids.length === 0) {
    showToast("标签页被浏览器拦截，请在地址栏右侧允许本站弹出窗口后重试");
    return;
  }

  const autoMark = state.summary?.settings?.auto_mark_read_on_open !== "0";
  if (autoMark) {
    await markRead({ bvids: openedBvids, is_read: true });
  }

  if (blocked > 0) {
    showToast(`已打开 ${openedBvids.length} 个视频，另有 ${blocked} 个被浏览器弹窗拦截`);
  } else {
    showToast(`已在新标签页打开 ${openedBvids.length} 个未读视频`);
  }
});

els.markAllReadBtn.addEventListener("click", async () => {
  const payload = { is_read: true };
  if (state.uid) {
    payload.uid = state.uid;
  } else if (state.category !== "全部") {
    payload.category = state.category;
  } else {
    payload.all = true;
  }
  const res = await api("/api/videos/read", {
    method: "POST",
    body: JSON.stringify(payload),
  });
  showToast(`已将 ${res.updated} 条视频标记为已读`);
  await refreshAllViews();
});

els.viewModeBtn.addEventListener("click", () => {
  state.viewMode = state.viewMode === "grid" ? "list" : "grid";
  localStorage.setItem("bv_view_mode", state.viewMode);
  applyViewModeButton();
  renderVideos();
});

els.themeBtn.addEventListener("click", () => {
  state.theme = state.theme === "dark" ? "light" : "dark";
  localStorage.setItem("bv_theme", state.theme);
  applyTheme();
});

els.searchInput.addEventListener("input", () => {
  syncSearchClearButton();
  clearTimeout(state.searchTimer);
  state.searchTimer = setTimeout(() => {
    state.query = els.searchInput.value;
    loadVideos(false);
  }, 180);
});

els.searchClearBtn.addEventListener("click", () => {
  clearTimeout(state.searchTimer);
  const hadValue = els.searchInput.value.length > 0 || state.query.length > 0;
  els.searchInput.value = "";
  state.query = "";
  syncSearchClearButton();
  els.searchInput.focus();
  if (hadValue) {
    loadVideos(false);
  }
});

els.channelFilterInput.addEventListener("input", () => {
  state.channelFilter = els.channelFilterInput.value;
  renderChannelList();
});

els.channelsToggleBtn.addEventListener("click", () => {
  const isOpen = els.channelsSection.classList.toggle("is-open");
  els.channelsToggleBtn.setAttribute("aria-expanded", isOpen ? "true" : "false");
});

els.navViews.addEventListener("click", (e) => {
  const btn = e.target.closest(".nav-item");
  if (!btn) return;
  state.tab = btn.dataset.tab;
  for (const el of els.navViews.querySelectorAll(".nav-item")) {
    el.classList.toggle("active", el === btn);
  }
  loadVideos(false);
});

els.categoryChips.addEventListener("click", (e) => {
  const chip = e.target.closest(".chip");
  if (!chip) return;
  state.category = chip.dataset.cat;
  state.uid = "";
  renderCategories(state.summary?.categories || []);
  renderChannelList();
  renderChannelBanner();
  loadVideos(false);
});

els.channelList.addEventListener("click", (e) => {
  const row = e.target.closest(".channel-row");
  if (!row) return;
  const uid = row.dataset.uid;
  state.uid = state.uid === uid ? "" : uid;
  renderChannelList();
  renderChannelBanner();
  loadVideos(false);
});

els.channelBanner.addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-banner-action]");
  if (!btn) return;
  const action = btn.dataset.bannerAction;
  const uid = btn.dataset.uid;
  if (action === "clear") {
    state.uid = "";
    renderChannelList();
    renderChannelBanner();
    loadVideos(false);
  } else if (action === "refresh") {
    const res = await api("/api/refresh", { method: "POST", body: JSON.stringify({ uid }) });
    if (res.started) updateRefreshBar(res.status);
  } else if (action === "read") {
    await markRead({ uid, is_read: true });
    showToast("该频道视频已全部标为已读");
  } else if (action === "pin") {
    const ch = state.channels.find((c) => c.uid === uid);
    await api("/api/channels/update", {
      method: "POST",
      body: JSON.stringify({ uid, pinned: ch?.pinned ? 0 : 1 }),
    });
    await refreshAllViews();
  }
});

els.videoContainer.addEventListener("click", async (e) => {
  const openLink = e.target.closest("[data-open-bvid]");
  if (openLink) {
    const bvid = openLink.dataset.openBvid;
    const autoMark = state.summary?.settings?.auto_mark_read_on_open !== "0";
    if (autoMark) {
      await markRead({ bvid, is_read: true });
    }
    return;
  }

  const upLink = e.target.closest("[data-filter-uid]");
  if (upLink) {
    state.uid = upLink.dataset.filterUid;
    renderChannelList();
    renderChannelBanner();
    loadVideos(false);
    return;
  }

  const readBtn = e.target.closest("[data-toggle-read]");
  if (readBtn) {
    const bvid = readBtn.dataset.toggleRead;
    const nextRead = Number(readBtn.dataset.nextRead) === 1;
    await markRead({ bvid, is_read: nextRead });
    return;
  }

  const starBtn = e.target.closest("[data-star-bvid]");
  if (starBtn) {
    const bvid = starBtn.dataset.starBvid;
    await api("/api/videos/star", { method: "POST", body: JSON.stringify({ bvid }) });
    await refreshAllViews();
  }
});

els.loadMoreBtn.addEventListener("click", () => {
  state.offset += state.limit;
  loadVideos(true);
});

// Modals
els.manageBtn.addEventListener("click", () => {
  els.manageModal.classList.remove("hidden");
  renderManageTable();
});

function populateHourSelectOptions(selectEl) {
  if (selectEl.options.length > 0) return;
  for (let h = 0; h < 24; h++) {
    const val = `${String(h).padStart(2, "0")}:00`;
    const opt = document.createElement("option");
    opt.value = val;
    opt.textContent = val;
    selectEl.appendChild(opt);
  }
}

function syncAutoWindowRangeState() {
  const active =
    els.settingAutoRefresh.value !== "0" && els.settingAutoWindowEnabled.checked;
  els.settingAutoWindowRange.classList.toggle("is-disabled", !active);
}

function syncDingtalkFieldsState() {
  els.settingDingtalkFields.classList.toggle(
    "is-disabled",
    !els.settingDingtalkEnabled.checked
  );
}

function updateBrowserNotifyPermLabel() {
  if (!("Notification" in window)) {
    els.browserNotifyPermText.textContent = "当前浏览器不支持桌面通知";
    return;
  }
  const perm = Notification.permission;
  const labels = {
    granted: "权限状态：已允许桌面弹窗",
    denied: "权限状态：已被阻止（请在浏览器地址栏左侧图标开启通知权限）",
    default: "权限状态：尚未授权",
  };
  els.browserNotifyPermText.textContent = labels[perm] || "";
}

function fireBrowserNotifications(newVideos) {
  if (!newVideos || newVideos.length === 0) return;
  if (!("Notification" in window) || Notification.permission !== "granted") return;

  if (newVideos.length <= 3) {
    for (const v of newVideos) {
      const notif = new Notification(`${v.channel_name} 更新了`, {
        body: v.title,
        icon: v.channel_face || undefined,
        tag: `bv-${v.bvid}`,
      });
      notif.onclick = () => {
        window.focus();
        const win = window.open(
          `https://www.bilibili.com/video/${encodeURIComponent(v.bvid)}`,
          "_blank"
        );
        if (win) {
          try {
            win.opener = null;
          } catch {
            // Ignore cross-origin opener restriction.
          }
        }
        if (state.summary?.settings?.auto_mark_read_on_open !== "0") {
          markRead({ bvid: v.bvid, is_read: true }).catch(() => {});
        }
        notif.close();
      };
    }
    return;
  }

  const preview = newVideos
    .slice(0, 3)
    .map((v) => `${v.channel_name}：${v.title}`)
    .join("\n");
  const notif = new Notification(`B站有 ${newVideos.length} 个新视频`, {
    body: newVideos.length > 3 ? `${preview}\n…` : preview,
    tag: "bv-batch",
  });
  notif.onclick = () => {
    window.focus();
    notif.close();
  };
}

async function seedKnownUnread() {
  try {
    const res = await api("/api/videos?tab=unread&limit=100");
    state.knownUnreadBvids = new Set((res.items || []).map((v) => v.bvid));
    state.lastKnownFullRefreshAt = Number(
      state.summary?.settings?.last_full_refresh_at || 0
    );
  } catch {
    // Keep null on error so next poll retries.
  }
}

async function checkBackgroundUpdatesForAlerts() {
  try {
    const prevRefreshAt = state.lastKnownFullRefreshAt;
    const prevUnreadCount = Number(state.summary?.unread_count || 0);
    await loadState();
    const curRefreshAt = Number(state.summary?.settings?.last_full_refresh_at || 0);
    const curUnreadCount = Number(state.summary?.unread_count || 0);

    if (curRefreshAt === prevRefreshAt && curUnreadCount <= prevUnreadCount) {
      return;
    }
    state.lastKnownFullRefreshAt = curRefreshAt;

    const res = await api("/api/videos?tab=unread&limit=60");
    const items = res.items || [];
    if (!state.knownUnreadBvids) {
      state.knownUnreadBvids = new Set(items.map((v) => v.bvid));
      return;
    }

    const newlyAdded = items.filter((v) => !state.knownUnreadBvids.has(v.bvid));
    for (const v of items) {
      state.knownUnreadBvids.add(v.bvid);
    }

    if (newlyAdded.length > 0) {
      await Promise.all([loadChannels(), loadVideos(false)]);
      if (state.summary?.settings?.browser_notify_enabled === "1") {
        fireBrowserNotifications(newlyAdded);
      }
    }
  } catch {
    // Ignore transient network errors during background polling.
  }
}

els.settingAutoRefresh.addEventListener("change", syncAutoWindowRangeState);
els.settingAutoWindowEnabled.addEventListener("change", syncAutoWindowRangeState);
els.settingDingtalkEnabled.addEventListener("change", syncDingtalkFieldsState);

els.settingBrowserNotify.addEventListener("change", async () => {
  if (
    els.settingBrowserNotify.checked &&
    "Notification" in window &&
    Notification.permission === "default"
  ) {
    await Notification.requestPermission();
  }
  updateBrowserNotifyPermLabel();
});

els.testDingtalkBtn.addEventListener("click", async () => {
  els.testDingtalkBtn.disabled = true;
  try {
    await api("/api/notify/test", {
      method: "POST",
      body: JSON.stringify({
        webhook: els.settingDingtalkWebhook.value.trim(),
        secret: els.settingDingtalkSecret.value.trim(),
      }),
    });
    showToast("钉钉测试消息已发送，请查看手机钉钉");
  } catch (err) {
    showToast(err.message);
  } finally {
    els.testDingtalkBtn.disabled = false;
  }
});

els.testBrowserNotifyBtn.addEventListener("click", async () => {
  if (!("Notification" in window)) {
    showToast("当前浏览器不支持桌面通知");
    return;
  }
  let perm = Notification.permission;
  if (perm === "default") {
    perm = await Notification.requestPermission();
  }
  updateBrowserNotifyPermLabel();
  if (perm !== "granted") {
    showToast("未获得桌面通知权限，请在浏览器地址栏允许通知");
    return;
  }
  const n = new Notification("BiliViewer 测试通知：通道正常", {
    body: "木鱼水心：这是一个桌面弹窗效果示例",
    tag: "bv-test",
  });
  n.onclick = () => {
    window.focus();
    n.close();
  };
  showToast("已触发桌面测试弹窗");
});

els.settingsBtn.addEventListener("click", () => {
  const s = state.summary?.settings || {};
  populateHourSelectOptions(els.settingAutoStart);
  populateHourSelectOptions(els.settingAutoEnd);
  els.settingAutoMarkRead.checked = s.auto_mark_read_on_open !== "0";
  els.settingAutoRefresh.value = s.auto_refresh_minutes || "0";
  els.settingAutoWindowEnabled.checked = s.auto_refresh_window_enabled === "1";
  els.settingAutoStart.value = s.auto_refresh_start || "07:00";
  els.settingAutoEnd.value = s.auto_refresh_end || "23:00";
  els.settingInitialHours.value = s.initial_unread_hours || "72";
  els.settingDingtalkEnabled.checked = s.dingtalk_enabled === "1";
  els.settingDingtalkWebhook.value = s.dingtalk_webhook || "";
  els.settingDingtalkSecret.value = s.dingtalk_secret || "";
  els.settingBrowserNotify.checked = s.browser_notify_enabled === "1";
  syncAutoWindowRangeState();
  syncDingtalkFieldsState();
  updateBrowserNotifyPermLabel();
  els.appVersionText.textContent = state.summary?.version
    ? `BiliViewer v${state.summary.version}`
    : "";
  els.settingsModal.classList.remove("hidden");
});

for (const btn of document.querySelectorAll("[data-close]")) {
  btn.addEventListener("click", () => {
    document.getElementById(btn.dataset.close).classList.add("hidden");
  });
}

for (const backdrop of document.querySelectorAll(".modal-backdrop")) {
  backdrop.addEventListener("click", (e) => {
    if (e.target === backdrop) backdrop.classList.add("hidden");
  });
}

els.doImportBtn.addEventListener("click", async () => {
  const text = els.importText.value.trim();
  if (!text) {
    showToast("请先粘贴频道链接或 UID");
    return;
  }
  try {
    const res = await api("/api/channels/import", {
      method: "POST",
      body: JSON.stringify({
        text,
        category: els.importCategory.value.trim() || "默认",
        refresh_new: true,
      }),
    });
    els.importText.value = "";
    showToast(`识别 ${res.found} 个频道，新增 ${res.imported} 个`);
    await refreshAllViews();
  } catch (err) {
    showToast(err.message);
  }
});

els.bookmarkFileInput.addEventListener("change", async (e) => {
  const file = e.target.files[0];
  if (!file) return;
  els.importText.value = await file.text();
  e.target.value = "";
  showToast("已读取文件内容，点击「批量添加并检查」即可导入");
});

els.syncListFileBtn.addEventListener("click", async () => {
  const res = await api("/api/channels/import", {
    method: "POST",
    body: JSON.stringify({ source: "list_file" }),
  });
  showToast(`已从 list.txt 同步：共 ${res.total_in_file} 个，新增 ${res.imported} 个`);
  await refreshAllViews();
});

els.manageSearchInput.addEventListener("input", renderManageTable);
els.onlyErrorCheck.addEventListener("change", renderManageTable);

els.manageTableWrap.addEventListener("change", async (e) => {
  const input = e.target.closest("[data-cat-uid]");
  if (!input) return;
  await api("/api/channels/update", {
    method: "POST",
    body: JSON.stringify({ uid: input.dataset.catUid, category: input.value.trim() || "默认" }),
  });
  showToast("分组已更新");
  await refreshAllViews();
});

els.manageTableWrap.addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-m-action]");
  if (!btn) return;
  const uid = btn.dataset.uid;
  const action = btn.dataset.mAction;
  if (action === "delete") {
    await api("/api/channels/update", { method: "POST", body: JSON.stringify({ uid, delete: true }) });
    if (state.uid === uid) state.uid = "";
    showToast("已删除频道并同步 list.txt");
  } else if (action === "toggle") {
    await api("/api/channels/update", {
      method: "POST",
      body: JSON.stringify({ uid, enabled: Number(btn.dataset.enabled) }),
    });
    showToast("已更新频道状态");
  }
  await refreshAllViews();
});

els.saveSettingsBtn.addEventListener("click", async () => {
  await api("/api/settings", {
    method: "POST",
    body: JSON.stringify({
      auto_mark_read_on_open: els.settingAutoMarkRead.checked ? "1" : "0",
      auto_refresh_minutes: els.settingAutoRefresh.value,
      auto_refresh_window_enabled: els.settingAutoWindowEnabled.checked ? "1" : "0",
      auto_refresh_start: els.settingAutoStart.value,
      auto_refresh_end: els.settingAutoEnd.value,
      initial_unread_hours: els.settingInitialHours.value,
      dingtalk_enabled: els.settingDingtalkEnabled.checked ? "1" : "0",
      dingtalk_webhook: els.settingDingtalkWebhook.value.trim(),
      dingtalk_secret: els.settingDingtalkSecret.value.trim(),
      browser_notify_enabled: els.settingBrowserNotify.checked ? "1" : "0",
    }),
  });
  els.settingsModal.classList.add("hidden");
  await loadState();
  showToast("设置已保存");
});

document.addEventListener("keydown", (e) => {
  if (e.key === "/" && document.activeElement.tagName !== "INPUT" && document.activeElement.tagName !== "TEXTAREA") {
    e.preventDefault();
    els.searchInput.focus();
  }
});

els.loginForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const password = els.loginPasswordInput.value;
  if (!password) return;
  els.loginSubmitBtn.disabled = true;
  try {
    const res = await fetch("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password }),
    });
    const data = await res.json();
    if (!res.ok) {
      els.loginError.textContent = data.error || "登录失败";
      els.loginError.classList.remove("hidden");
      return;
    }
    hideLoginOverlay();
    els.logoutBtn.classList.remove("hidden");
    await refreshAllViews();
    await seedKnownUnread();
  } catch (err) {
    els.loginError.textContent = err.message || "网络错误";
    els.loginError.classList.remove("hidden");
  } finally {
    els.loginSubmitBtn.disabled = false;
  }
});

els.logoutBtn.addEventListener("click", async () => {
  await fetch("/api/auth/logout", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
  showLoginOverlay();
});

// Init
(async function init() {
  applyTheme();
  applyViewModeButton();
  syncSearchClearButton();
  const auth = await api("/api/auth/status");
  if (auth.auth_enabled) {
    els.logoutBtn.classList.remove("hidden");
    if (!auth.authenticated) {
      showLoginOverlay();
      return;
    }
  }
  await refreshAllViews();
  await seedKnownUnread();
  setInterval(() => {
    if (!els.loginOverlay.classList.contains("hidden")) return;
    renderSummaryPill();
    const summary = state.summary;
    const autoMin = Number(summary?.settings?.auto_refresh_minutes || 0);
    if (autoMin > 0 && !summary?.refresh?.is_running) {
      checkBackgroundUpdatesForAlerts();
    }
  }, 30000);
})();
