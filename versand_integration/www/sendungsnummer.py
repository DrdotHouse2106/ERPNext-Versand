import frappe

from versand_integration.strecke import check_link, get_summary, valid_link

no_cache = 1


def get_context(context):
	args = frappe.form_dict
	context.no_breadcrumbs = True
	context.title = "Sendungsnummer eintragen"
	context.error = check_link(args.get("dn"), args.get("exp"), args.get("sig"))
	context.link = {"dn": args.get("dn"), "exp": args.get("exp"), "sig": args.get("sig")}
	context.summary = None if context.error else get_summary(args.get("dn"))
	# Die Rechnung kommt oft später als die Sendungsnummer, der Link gilt dafür weiter
	context.invoice = valid_link(args.get("dn"), args.get("exp"), args.get("sig"))
