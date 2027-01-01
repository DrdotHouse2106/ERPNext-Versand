import frappe

from versand_integration.lieferant import current_supplier, page_data

no_cache = 1
sitemap = 0


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/lieferant"
		raise frappe.Redirect
	context.no_cache = 1
	context.valid = bool(current_supplier(throw=False))
	context.csrf = frappe.sessions.get_csrf_token()
	if context.valid:
		context.data = page_data()
