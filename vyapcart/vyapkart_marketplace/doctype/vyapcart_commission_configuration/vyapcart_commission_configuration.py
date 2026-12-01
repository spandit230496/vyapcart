import frappe
from frappe.model.document import Document


class VyapcartCommissionConfiguration(Document):
    def validate(self):
        # Default rate must be a non-negative percentage
        if self.default_commission_rate is not None and (self.default_commission_rate < 0 or self.default_commission_rate > 100):
            frappe.throw("Default commission rate must be between 0 and 100")
