frappe.ui.form.on("Vyapcart Vendor Order", {
	refresh: function (frm) {
		if (frm.is_new()) return;
		const status = frm.doc.status;

		const call = (method, extra) => {
			return frappe.call({
				method: "vyapcart.api." + method,
				args: Object.assign({ vendor_order: frm.doc.name }, extra || {}),
				callback: function (r) {
					if (r.message && r.message.status) {
						frm.reload_doc();
						frappe.show_alert({ message: "Status updated to " + r.message.status, indicator: "green" });
					}
				},
				freeze: true,
				freeze_message: __("Updating status…"),
			});
		};

		// Pending -> Accept / Reject
		if (status === "Pending") {
			frm.add_custom_button(__("Accept Order"), function () {
				call("accept_vendor_order");
			}).addClass("btn-primary");
			frm.add_custom_button(__("Reject"), function () {
				frappe.prompt(
					[{ fieldname: "reason", fieldtype: "Data", label: "Rejection reason", reqd: 1 }],
					function (values) {
						call("reject_vendor_order", { reason: values.reason });
					},
					__("Reject Order")
				);
			});
		}

		// Accepted -> Start processing
		if (status === "Accepted") {
			frm.add_custom_button(__("Start Processing"), function () {
				call("start_processing_vendor_order");
			}).addClass("btn-primary");
		}

		// Processing -> Mark packed
		if (status === "Processing") {
			frm.add_custom_button(__("Mark Packed"), function () {
				call("mark_packed_vendor_order");
			}).addClass("btn-primary");
		}

		// Packed -> Ship
		if (status === "Packed") {
			frm.add_custom_button(__("Mark Shipped"), function () {
				call("mark_shipped_vendor_order");
			}).addClass("btn-primary");
		}

		// Shipped -> Complete
		if (status === "Shipped") {
			frm.add_custom_button(__("Complete Order"), function () {
				call("complete_vendor_order");
			}).addClass("btn-primary");
		}
	},
});
