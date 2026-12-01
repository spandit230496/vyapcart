frappe.ui.form.on("Vyapcart Return Request", {
	refresh: function (frm) {
		if (frm.is_new()) return;
		const status = frm.doc.status;

		const call = (method, extra) => {
			return frappe.call({
				method: "vyapcart.api." + method,
				args: Object.assign({ request: frm.doc.name }, extra || {}),
				callback: function (r) {
					if (r.message && r.message.status) {
						frm.reload_doc();
						frappe.show_alert({ message: "Return request " + r.message.status, indicator: "green" });
					}
				},
				freeze: true,
				freeze_message: __("Updating…"),
			});
		};

		// Pending -> Approve (posts ERPNext Credit Note) / Reject
		if (status === "Pending") {
			frm.add_custom_button(__("Approve Return"), function () {
				call("approve_return_request");
			}).addClass("btn-primary");
			frm.add_custom_button(__("Reject"), function () {
				frappe.prompt(
					[{ fieldname: "reason", fieldtype: "Data", label: "Rejection reason" }],
					function (values) {
						call("reject_return_request", { reason: values.reason });
					},
					__("Reject Return Request")
				);
			});
		}

		// Approved -> Complete (refund settled)
		if (status === "Approved") {
			frm.add_custom_button(__("Complete Return"), function () {
				call("complete_return_request");
			}).addClass("btn-primary");
		}
	},
});
