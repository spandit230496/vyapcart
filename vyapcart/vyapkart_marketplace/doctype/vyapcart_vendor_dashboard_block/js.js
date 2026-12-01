// Vendor Dashboard block logic.
// root_element is provided by Frappe; this script runs once the block is injected.
(function () {
  "use strict";

  const root = root_element;
  if (!root) return;

  const METRICS = [
    { key: "total_orders", label: "Total Orders", color: "blue", icon: "🛒" },
    { key: "pending_orders", label: "Pending Orders", color: "amber", icon: "⏳" },
    { key: "processing_orders", label: "Processing", color: "violet", icon: "⚙️" },
    { key: "completed_orders", label: "Completed", color: "green", icon: "✅" },
    { key: "total_sales", label: "Total Sales", color: "cyan", icon: "💰", money: true },
    { key: "total_commission", label: "Commission", color: "rose", icon: "📊", money: true },
    { key: "available_earnings", label: "Available Earnings", color: "teal", icon: "🏦", money: true },
    { key: "pending_payout", label: "Pending Payout", color: "orange", icon: "💸", money: true },
  ];

  const STATUS_COLORS = {
    "Draft": "#94a3b8", "Pending": "#f59e0b", "Accepted": "#8b5cf6",
    "Processing": "#3b82f6", "Packed": "#06b6d4", "Shipped": "#6366f1",
    "Delivered": "#10b981", "Completed": "#10b981", "Cancelled": "#ef4444", "Rejected": "#ef4444",
  };

  function fmtMoney(v) {
    const n = Number(v || 0);
    return "₹" + n.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  // Escape dynamic DB strings before HTML injection (XSS hardening).
  // Order name/status/date come from DB records; escape to be safe.
  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function statusColor(s) { return STATUS_COLORS[s] || "#94a3b8"; }

  function renderCards(metrics) {
    const wrap = root.querySelector("#vpd-cards");
    if (!wrap) return;
    wrap.innerHTML = "";
    METRICS.forEach((m) => {
      const val = metrics[m.key] || 0;
      const el = document.createElement("div");
      el.className = "vpd-metric c-" + m.color;
      el.innerHTML =
        '<div class="vpd-metric-icon">' + m.icon + "</div>" +
        '<div class="vpd-metric-label">' + m.label + "</div>" +
        '<div class="vpd-metric-value">' + (m.money ? fmtMoney(val) : val) + "</div>";
      wrap.appendChild(el);
    });
  }

  function renderSalesTrend(data) {
    const chart = root.querySelector("#vpd-sales-chart");
    if (!chart) return;
    const vals = (data || []).map((d) => d.value);
    const labels = (data || []).map((d) => d.label);
    const max = Math.max.apply(null, vals.concat([1]));
    const bars = (data || []).map((d, i) => {
      const h = Math.max(4, Math.round((d.value / max) * 150));
      return (
        '<div class="vpd-bar-wrap" style="flex:1;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;height:180px">' +
        '<div class="vpd-bar-value" style="font-size:11px;color:#64748b;margin-bottom:4px">' + fmtMoney(d.value) + "</div>" +
        '<div class="vpd-bar" style="width:70%;max-width:38px;height:' + h + 'px;border-radius:6px 6px 2px 2px;background:linear-gradient(180deg,#6366f1,#8b5cf6)"></div>' +
        '<div class="vpd-bar-label" style="font-size:11px;color:#64748b;margin-top:6px">' + labels[i] + "</div>" +
        "</div>"
      );
    }).join("");
    chart.innerHTML =
      '<div style="display:flex;align-items:flex-end;gap:8px;height:200px">' +
      (bars || '<div class="vpd-empty">No sales data yet</div>') +
      "</div>";
  }

  function renderDonut(data) {
    const wrap = root.querySelector("#vpd-status-chart");
    if (!wrap) return;
    const items = (data || []).filter((d) => d.value > 0);
    if (!items.length) {
      wrap.innerHTML = '<div class="vpd-empty">No orders yet</div>';
      return;
    }
    const total = items.reduce((s, d) => s + d.value, 0);
    let offset = 0;
    const segs = items.map((d) => {
      const pct = (d.value / total) * 100;
      const seg = '<circle r="42" cx="50" cy="50" fill="none" stroke="' + d.color + '" stroke-width="14" stroke-dasharray="' + (pct * 2.64) + " " + (264 - pct * 2.64) + '" stroke-dashoffset="' + (25 - offset * 2.64) + '" transform="rotate(-90 50 50)"></circle>';
      offset += pct;
      return seg;
    }).join("");
    const legend = items.map((d) =>
      '<div style="display:flex;align-items:center;gap:8px;font-size:12px;margin:4px 0">' +
      '<span style="width:10px;height:10px;border-radius:3px;background:' + d.color + '"></span>' +
      "<span>" + d.label + " (" + d.value + ")</span></div>"
    ).join("");
    wrap.innerHTML =
      '<div style="display:flex;align-items:center;gap:20px;flex-wrap:wrap">' +
      '<svg viewBox="0 0 100 100" width="150" height="150">' + segs +
      '<text x="50" y="48" text-anchor="middle" font-size="16" font-weight="700" fill="#0f172a">' + total + "</text>" +
      '<text x="50" y="62" text-anchor="middle" font-size="9" fill="#64748b">orders</text></svg>' +
      '<div>' + legend + "</div></div>";
  }

  function renderRecent(orders) {
    const body = root.querySelector("#vpd-recent-body");
    const count = root.querySelector("#vpd-recent-count");
    if (!body) return;
    const list = orders || [];
    if (count) count.textContent = list.length + " orders";
    if (!list.length) {
      body.innerHTML = '<tr><td colspan="4"><div class="vpd-empty">No recent orders</div></td></tr>';
      return;
    }
    body.innerHTML = list.map((o) =>
      "<tr>" +
      "<td><strong>" + esc(o.name) + "</strong></td>" +
      '<td><span class="vpd-status-pill" style="background:' + statusColor(o.status) + '22;color:' + statusColor(o.status) + '">' + esc(o.status) + "</span></td>" +
      "<td>" + esc(o.transaction_date) + "</td>" +
      '<td class="vpd-right vpd-amount">' + fmtMoney(o.total_amount) + "</td>" +
      "</tr>"
    ).join("");
  }

  function renderPayout(amount) {
    const el = root.querySelector("#vpd-payout-amount");
    if (el) el.textContent = fmtMoney(amount);
  }

  function setLoading(on) {
    const btn = root.querySelector("#vpd-refresh");
    if (btn) btn.classList.toggle("loading", on);
    const cards = root.querySelector("#vpd-cards");
    if (on && cards && !cards.children.length) {
      cards.innerHTML = '<div class="vpd-loading">Loading dashboard…</div>';
    }
  }

  function load() {
    setLoading(true);
    frappe.call({
      method: "vyapcart.dashboard.get_vendor_dashboard",
      callback: function (r) {
        setLoading(false);
        if (!r || !r.message) return;
        const d = r.message;
        const m = d.metrics || {};
        renderPayout(m.pending_payout);
        renderCards(m);
        renderSalesTrend(d.charts && d.charts.sales_trend);
        renderDonut(d.charts && d.charts.order_status);
        renderRecent(d.recent_orders);
        const greeting = root.querySelector("#vpd-greeting");
        if (greeting && d.vendor) greeting.textContent = "Welcome, " + d.vendor;
        const badge = root.querySelector("#vpd-role-badge");
        if (badge && d.is_admin) badge.textContent = "Admin View";
      },
      error: function (err) {
        setLoading(false);
        const cards = root.querySelector("#vpd-cards");
        if (cards) cards.innerHTML = '<div class="vpd-empty">Failed to load dashboard</div>';
      },
    });
  }

  const refreshBtn = root.querySelector("#vpd-refresh");
  if (refreshBtn) refreshBtn.addEventListener("click", load);
  load();
})();
