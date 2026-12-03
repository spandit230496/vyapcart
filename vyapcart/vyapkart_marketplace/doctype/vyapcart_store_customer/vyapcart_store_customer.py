import frappe
from frappe.model.document import Document


class VyapcartStoreCustomer(Document):
    def validate(self):
        if self.email and "@" not in self.email:
            frappe.throw(f"Invalid email: {self.email}")
        # Phone: Indian mobile — 10 digits, must start with 6-9.
        if self.phone:
            digits = "".join(c for c in str(self.phone) if c.isdigit())
            if len(digits) != 10 or digits[0] not in "6789":
                frappe.throw(f"Invalid mobile number: {self.phone}")
        # Uniqueness: another customer must not already hold this email/phone.
        if self.email:
            dup = frappe.db.get_value(
                "Vyapcart Store Customer",
                {"email": self.email, "name": ["!=", self.name]},
                "name",
            )
            if dup:
                frappe.throw(f"Email {self.email} is already used by another account.")
        if self.phone:
            dup = frappe.db.get_value(
                "Vyapcart Store Customer",
                {"phone": self.phone, "name": ["!=", self.name]},
                "name",
            )
            if dup:
                frappe.throw(f"Mobile {self.phone} is already used by another account.")
