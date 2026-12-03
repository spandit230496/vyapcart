frappe.ui.form.on("Vyapcart Marketplace Order", {
	refresh: function (frm) {
		// Only show logistics actions for orders that have been paid / are eligible.
		const eligible = ["Paid", "Pending", "Unpaid"].includes(frm.doc.payment_status);
		const already_sent = (frm.doc.logistics_status || "").toLowerCase() !== "not sent to logistics";

		if (eligible && !already_sent) {
			frm.add_custom_button(
				__("Send for Processing"),
				function () {
					// Prompt for the logistics provider, then send to logistics (vyapship).
					let providers = [];
					frappe.call({
						method: "vyapcart.api.list_logistics_providers",
						callback: function (r) {
							if (r.message && r.message.length) {
								providers = r.message;
								let options = providers.map(function (p) {
									return { label: p.provider_name || p.name, value: p.name };
								});
								frappe.prompt(
									[
										{
											fieldname: "provider",
											label: __("Logistics Provider"),
											fieldtype: "Select",
											options: options,
											reqd: 1,
										},
									],
									function (values) {
										frappe.show_loading(__("Sending to logistics..."));
										frappe.call({
											method: "vyapcart.api.accept_order_for_logistics",
											args: {
												order: frm.doc.name,
												provider: values.provider,
											},
											callback: function (res) {
												frappe.hide_loading();
												if (res.message) {
													frappe.msgprint(
														__("Order sent to logistics. Shipment: {0}", [
															res.message.shipment,
														])
													);
													frm.reload_doc();
												}
											},
											error: function (err) {
												frappe.hide_loading();
												frappe.msgprint(__("Failed to send to logistics."));
											},
										});
									},
									__("Send for Processing"),
									__("Send")
								);
							} else {
								frappe.msgprint(__("No logistics providers available. Add one in vyapship (Logistics Provider)."));
							}
						},
					});
				},
				__("Logistics")
			);
		}

		if (already_sent) {
			frm.add_custom_button(
				__("Logistics Status"),
				function () {
					frappe.call({
						method: "vyapcart.api.get_order_logistics",
						args: { order: frm.doc.name },
						callback: function (r) {
							if (r.message) {
								frappe.msgprint(
									__("Status: {0}\nProvider: {1}\nTracking: {2}", [
										r.message.logistics_status,
										r.message.logistics_provider || "-",
										r.message.tracking_number || "-",
									])
								);
							}
						},
					});
				},
				__("Logistics")
			);
		}
	},
});
