import frappe
from frappe.model.document import Document


class VyapcartStoreCustomer(Document):
    def validate(self):
        if self.email and "@" not in self.email:
            frappe.throw(f"Invalid email: {self.email}")
