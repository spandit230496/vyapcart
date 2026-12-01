"""Probe: inspect SO Test Co default accounts for Payment Entry."""
import frappe


def run():
    out = {}
    company = "SO Test Co"
    out["company"] = company
    out["default_cash_account"] = frappe.db.get_value("Company", company, "default_cash_account")
    out["default_payable_account"] = frappe.db.get_value("Company", company, "default_payable_account")
    out["default_receivable_account"] = frappe.db.get_value("Company", company, "default_receivable_account")
    # All cash accounts
    out["cash_accounts"] = frappe.get_all("Account", filters={"company": company, "account_type": "Cash"}, fields=["name", "account_currency"], limit=5)
    out["payable_accounts"] = frappe.get_all("Account", filters={"company": company, "account_type": "Payable"}, fields=["name", "account_currency"], limit=5)
    return out
