// Neotec Signal — Cockpit: one screen for Ledger Pulse, Financial Health, Cash Lab and Treasury.
frappe.pages["signal-cockpit"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Signal Cockpit"), single_column: true });
	const cockpit = new SignalCockpit(page);
	wrapper.cockpit = cockpit;
	cockpit.init();
};

frappe.pages["signal-cockpit"].on_page_show = function (wrapper) {
	if (wrapper.cockpit) wrapper.cockpit.load();
};

class SignalCockpit {
	constructor(page) {
		this.page = page;
		this.ar = (frappe.boot.lang || "en").startsWith("ar");
		this.$body = $('<div class="ns-grid"></div>').appendTo(page.main);
	}

	init() {
		this.company = this.page.add_field({
			fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company",
			default: frappe.defaults.get_user_default("company"),
			change: () => this.load(),
		});
		this.page.set_primary_action(__("Refresh"), () => this.load(), "refresh");
		this.page.add_menu_item(__("Run Ledger Pulse"), () => this.action("neotec_signal.api.run_pulse"));
		this.page.add_menu_item(__("Run Financial Health"), () => this.action("neotec_signal.api.run_health"));
		this.page.add_menu_item(__("Run Cash Forecast"), () => this.action("neotec_signal.api.run_cash"));
		this.page.add_menu_item(__("Signal Settings"), () => frappe.set_route("Form", "Signal Settings"));
		this.page.add_menu_item(__("Statement Line Map"), () =>
			frappe.set_route("Form", "Statement Line Map", this.company.get_value()));
	}

	action(method) {
		frappe.call({ method, args: { company: this.company.get_value() }, freeze: true, freeze_message: __("Calculating…") })
			.then((r) => {
				const m = r.message;
				if (m && m.message) frappe.msgprint(m.message);
				this.load();
			});
	}

	load() {
		frappe.call({ method: "neotec_signal.api.get_cockpit", args: { company: this.company.get_value() } })
			.then((r) => this.render(r.message || {}));
	}

	t(en, ar) { return this.ar && ar ? ar : en; }
	esc(v) { return frappe.utils.escape_html(v == null ? "" : String(v)); }
	money(v) { return v == null ? "—" : format_currency(v, this.currency, 0); }
	num(v, d = 2) { return v == null ? "—" : Number(v).toLocaleString(undefined, { maximumFractionDigits: d, minimumFractionDigits: d }); }
	pct(v, d = 1) { return v == null ? "—" : `${Number(v).toFixed(d)}%`; }

	card(title, html, cls = "") {
		return $(`<div class="ns-card ${cls}"><h4>${this.esc(title)}</h4>${html}</div>`).appendTo(this.$body);
	}

	render(d) {
		this.currency = d.currency || "SAR";
		this.$body.empty();
		this.renderPulse(d);
		this.renderHealth(d);
		this.renderCash(d);
		(d.portfolios || []).forEach((pf) => this.renderPortfolio(pf));
		if (!(d.portfolios || []).length) {
			this.card(__("Treasury Portfolio"), `<p class="ns-empty">${__("No treasury portfolio yet.")}</p>
				<button class="btn btn-sm btn-default">${__("Create Portfolio")}</button>`)
				.find("button").on("click", () => frappe.new_doc("Treasury Portfolio", { company: d.company }));
		}
		this.renderQr(d);
		this.renderRegistry(d);
	}

	renderPulse(d) {
		const p = d.pulse;
		if (!p) {
			this.card(__("Ledger Pulse"), `<p class="ns-empty">${__("No pulse yet. Use Menu → Run Ledger Pulse.")}</p>`);
			return;
		}
		const drivers = (p.drivers || []).map((x) =>
			`<tr><td>${this.esc(__(x.line))}</td><td class="${x.direction === "up" ? "ns-up" : "ns-down"}">${x.direction === "up" ? "▲" : "▼"}</td>
			<td class="num">${this.pct(x.share, 0)}</td><td class="num">${this.money(x.movement)}</td><td class="num">${this.money(x.typical)}</td></tr>`).join("");
		const $c = this.card(__("Ledger Pulse"), `
			<div style="display:flex;align-items:baseline;gap:12px">
				<div class="ns-kpi">${this.num(p.score, 0)}<span class="ns-sub"> / 100</span></div>
				<span class="ns-pill ns-${this.esc(p.level)}">${this.esc(__(p.level))}</span>
				<span class="ns-sub">${this.esc(p.date)}</span>
			</div>
			<div class="ns-narrative">${this.esc(this.t(p.narrative, p.narrative_ar))}</div>
			<table class="ns-table"><tr><th>${__("Line")}</th><th></th><th class="num">${__("Share")}</th><th class="num">${__("Today")}</th><th class="num">${__("Typical")}</th></tr>${drivers}</table>
			<div class="ns-pulse-chart"></div>`);
		const trend = d.pulse_trend || [];
		if (trend.length > 1) {
			new frappe.Chart($c.find(".ns-pulse-chart")[0], {
				type: "line", height: 160, colors: ["#0FA3A3"],
				data: { labels: trend.map((x) => x.pulse_date), datasets: [{ name: __("Pulse"), values: trend.map((x) => x.score || 0) }],
					yMarkers: [{ label: __("Elevated"), value: 85 }] },
				axisOptions: { xIsSeries: 1, xAxisMode: "tick" }, lineOptions: { hideDots: 1 },
			});
		}
		$c.css("cursor", "pointer").on("dblclick", () => frappe.set_route("Form", "Pulse Score", p.name));
	}

	renderHealth(d) {
		const h = d.health;
		if (!h) {
			this.card(__("Financial Health"), `<p class="ns-empty">${__("No health run yet. Use Menu → Run Financial Health.")}</p>`);
			return;
		}
		const latestLabel = (h.ratios || []).length ? h.ratios[h.ratios.length - 1].period_label : "";
		const pick = ["current_ratio", "dso", "ccc", "gross_margin", "net_margin", "roe", "debt_to_equity", "interest_coverage", "cash_conversion"];
		const byCode = {};
		(h.ratios || []).forEach((r) => { if (r.period_label === latestLabel) byCode[r.ratio_code] = r; });
		const fmt = (r) => r.unit === "pct" ? this.pct(r.value * 100) : r.unit === "days" ? `${this.num(r.value, 0)} ${__("days")}` : this.num(r.value);
		const rows = pick.filter((c) => byCode[c]).map((c) =>
			`<tr><td>${this.esc(__(byCode[c].ratio_label))}</td><td class="num">${fmt(byCode[c])}</td></tr>`).join("");
		this.card(__("Financial Health"), `
			<div style="display:flex;gap:20px;align-items:center">
				<div class="ns-grade">${this.esc(h.grade || "—")}</div>
				<div>
					<div>Altman Z'': <b>${this.num(h.altman_z)}</b> <span class="ns-pill ns-${this.esc(h.altman_zone)}">${this.esc(__(h.altman_zone || ""))}</span></div>
					<div>Piotroski: <b>${h.piotroski_score == null ? "—" : h.piotroski_score + "/9"}</b></div>
					<div>Beneish: <b>${this.num(h.beneish_score)}</b> ${h.beneish_flag ? `<span class="ns-pill ns-turbulent">${__("Review")}</span>` : ""}</div>
					<div>${__("Distress models signalling")}: <b>${this.esc(h.distress_signals || "—")}</b></div>
					${h.eva_amount != null ? `<div>EVA: <b class="${h.eva_amount < 0 ? "ns-up" : "ns-down"}">${this.money(h.eva_amount)}</b> <span class="ns-sub">ROIC ${this.pct(h.roic_value)} vs WACC ${this.pct(h.wacc_used)}</span></div>` : ""}
				</div>
			</div>
			<div class="ns-narrative">${this.esc(this.t(h.narrative, h.narrative_ar))}</div>
			<table class="ns-table"><tr><th>${this.esc(latestLabel)}</th><th></th></tr>${rows}</table>
			<a href="/app/financial-health-run/${encodeURIComponent(h.name)}">${__("All ratios")} →</a>`);
	}

	renderCash(d) {
		const c = d.cash;
		if (!c) {
			this.card(__("Cash Lab"), `<p class="ns-empty">${__("No forecast yet. Use Menu → Run Cash Forecast.")}</p>`, "ns-wide");
			return;
		}
		const coll = (c.collections || []).map((x) =>
			`<tr><td>${this.esc(x.customer)}</td><td><a href="/app/sales-invoice/${encodeURIComponent(x.sales_invoice)}">${this.esc(x.sales_invoice)}</a></td>
			<td class="num">${this.money(x.amount)}</td><td class="num">${this.num(x.expected_days_to_cash, 0)} ${__("days")}</td></tr>`).join("");
		const $c = this.card(__("Cash Lab — 13-week forecast"), `
			<div style="display:flex;gap:24px;flex-wrap:wrap">
				<div><div class="ns-sub">${__("Opening cash")}</div><div class="ns-kpi" style="font-size:24px">${this.money(c.opening_balance)}</div></div>
				<div><div class="ns-sub">${__("Chance of breaching buffer")}</div><div class="ns-kpi" style="font-size:24px">${this.pct(c.overall_breach_prob, 0)}</div></div>
				<div><div class="ns-sub">${__("Weakest week (P10)")}</div><div class="ns-kpi" style="font-size:24px">${this.money(c.worst_p10)}</div></div>
			</div>
			<div class="ns-narrative">${this.esc(this.t(c.narrative, c.narrative_ar))}</div>
			<div class="ns-cash-chart"></div>
			<h4 style="margin-top:8px">${__("Chase first")}</h4>
			<table class="ns-table">${coll || `<tr><td class="ns-empty">${__("No open receivables")}</td></tr>`}</table>`, "ns-wide");
		const w = c.weeks || [];
		if (w.length) {
			new frappe.Chart($c.find(".ns-cash-chart")[0], {
				type: "line", height: 220, colors: ["#d9534f", "#14143C", "#0FA3A3"],
				data: {
					labels: w.map((x) => `W${x.week}`),
					datasets: [
						{ name: __("P10 (low)"), values: w.map((x) => x.p10) },
						{ name: __("P50 (likely)"), values: w.map((x) => x.p50) },
						{ name: __("P90 (high)"), values: w.map((x) => x.p90) },
					],
					yMarkers: c.buffer ? [{ label: __("Buffer"), value: c.buffer }] : [],
				},
				lineOptions: { regionFill: 0, hideDots: 1 },
				tooltipOptions: { formatTooltipY: (v) => this.money(v) },
			});
		}
	}

	renderPortfolio(pf) {
		const s = pf.snapshot;
		if (!s) {
			this.card(`${__("Treasury")} — ${pf.name}`, `<p class="ns-empty">${__("No snapshot yet.")}</p>
				<a href="/app/treasury-portfolio/${encodeURIComponent(pf.name)}">${__("Open portfolio")} →</a>`);
			return;
		}
		const breaches = s.breaches ? `<div class="ns-pill ns-turbulent" style="white-space:normal">${this.esc(s.breaches)}</div>` : "";
		const $c = this.card(`${__("Treasury")} — ${pf.name}`, `
			<div style="display:flex;gap:20px;flex-wrap:wrap">
				<div><div class="ns-sub">${__("Market value")}</div><div class="ns-kpi" style="font-size:24px">${this.money(pf.market_value)}</div></div>
				<div><div class="ns-sub">${__("Return YTD")}</div><div class="ns-kpi" style="font-size:24px">${this.pct(s.return_ytd)}</div></div>
				<div><div class="ns-sub">${__("1-day VaR")}</div><div class="ns-kpi" style="font-size:24px">${this.money(s.var_amount)}</div></div>
			</div>
			<div class="ns-sub">${__("Volatility")} ${this.pct(s.volatility)} · Sharpe ${this.num(s.sharpe)} · ${__("Max drawdown")} ${this.pct(s.max_drawdown)} · ${__("Liquid in 7 days")} ${this.pct(s.liquid_7d_pct, 0)}</div>
			<div class="ns-sub">${__("Money-weighted return")} ${this.pct(s.money_weighted_return)} · ${__("Current drawdown")} ${this.pct(s.current_drawdown)}${s.fi_modified_duration ? ` · ${__("Sukuk/placement duration")} ${this.num(s.fi_modified_duration)} ${__("yrs")} · DV01 ${this.money(s.fi_dv01)}` : ""}</div>
			${breaches}
			<div class="ns-narrative">${this.esc(this.t(s.narrative, s.narrative_ar))}</div>
			<div class="ns-alloc"></div><div class="ns-value"></div>
			<a href="/app/treasury-portfolio/${encodeURIComponent(pf.name)}">${__("Open portfolio")} →</a>`);
		const alloc = (s.allocation || []).filter((x) => x.market_value > 0);
		if (alloc.length) {
			new frappe.Chart($c.find(".ns-alloc")[0], {
				type: "donut", height: 200,
				data: { labels: alloc.map((x) => x.instrument), datasets: [{ values: alloc.map((x) => Math.round(x.market_value)) }] },
			});
		}
		const ser = s.series || {};
		if ((ser.dates || []).length > 2) {
			new frappe.Chart($c.find(".ns-value")[0], {
				type: "line", height: 160, colors: ["#14143C"],
				data: { labels: ser.dates, datasets: [{ name: __("Value"), values: ser.values }] },
				axisOptions: { xIsSeries: 1, xAxisMode: "tick" }, lineOptions: { hideDots: 1, regionFill: 1 },
			});
		}
	}

	renderQr(d) {
		const q = d.qr || {};
		this.card(__("Supplier e-Invoice QR"), `
			<table class="ns-table">
				<tr><td>${__("Verified")}</td><td class="num">${q.Verified || 0}</td></tr>
				<tr><td>${__("Mismatch")}</td><td class="num ns-up">${q.Mismatch || 0}</td></tr>
				<tr><td>${__("Invalid")}</td><td class="num ns-up">${q.Invalid || 0}</td></tr>
			</table>
			<a href="/app/purchase-invoice?signal_qr_status=Mismatch">${__("Review mismatches")} →</a>`);
	}

	renderRegistry(d) {
		const rows = (d.registry || []).map((r) =>
			`<tr><td><a href="/app/signal-definition/${encodeURIComponent(r.name)}">${this.esc(__(r.title))}</a></td>
			<td><span class="ns-pill ${r.status === "Active" ? "ns-calm" : "ns-elevated"}">${this.esc(__(r.status))}</span></td>
			<td class="ns-sub">${r.last_run ? frappe.datetime.comment_when(r.last_run) : "—"}</td></tr>`).join("");
		this.card(__("Signal Registry"), `<table class="ns-table">${rows}</table>`);
	}
}
