#!/usr/bin/env python3
"""Structural guard for neotec_signal. Run before every release:

	python3 verify_tree.py

Checks (no bench needed):
 1. every Python file compiles
 2. every DocType folder has __init__.py, <name>.json and <name>.py; JSON name matches folder;
    module is "Neotec Signal"; field_order matches fields; fieldnames unique
 3. Link / Table options point to a DocType in this app or a known ERPNext / Frappe DocType;
    Table options point to child tables; controller class name matches
 4. hooks.py dotted paths resolve to real functions; doctype_js files exist
 5. whitelisted API functions exist; page and workspace JSON load
 6. translations CSV parses with 3 columns
 7. no third-party product names in shipped files
"""

import ast
import csv
import json
import os
import py_compile
import re
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.join(ROOT, "neotec_signal")
MOD = os.path.join(PKG, "neotec_signal")
CORE = {"Company", "Account", "Currency", "Customer", "Supplier", "Sales Invoice", "Purchase Invoice", "Journal Entry",
	"Role", "User", "DocType", "Fiscal Year"}
BANNED = re.compile(r"finrl|fingpt|financetoolkit|finance\s*toolkit|financeportfolio|fundamentalsquantifier|"
	r"ai4finance|moov|optiver|jerbouma|financial-lab|finlab", re.I)

errors = []


def err(msg):
	errors.append(msg)


def check_python():
	for base, _dirs, files in os.walk(ROOT):
		if "/." in base or "__pycache__" in base:
			continue
		for f in files:
			if f.endswith(".py"):
				try:
					py_compile.compile(os.path.join(base, f), doraise=True)
				except py_compile.PyCompileError as exc:
					err(f"compile: {exc}")


def check_doctypes():
	dt_dir = os.path.join(MOD, "doctype")
	specs = {}
	for folder in sorted(os.listdir(dt_dir)):
		path = os.path.join(dt_dir, folder)
		if not os.path.isdir(path) or folder.startswith("__"):
			continue
		for need in ("__init__.py", f"{folder}.json", f"{folder}.py"):
			if not os.path.exists(os.path.join(path, need)):
				err(f"doctype {folder}: missing {need}")
		with open(os.path.join(path, f"{folder}.json")) as fh:
			d = json.load(fh)
		specs[d["name"]] = (folder, d)
		if d["name"].lower().replace(" ", "_") != folder:
			err(f"doctype {folder}: name '{d['name']}' does not match folder")
		if d.get("module") != "Neotec Signal":
			err(f"doctype {folder}: wrong module {d.get('module')}")
		names = [f["fieldname"] for f in d["fields"]]
		if len(names) != len(set(names)):
			err(f"doctype {folder}: duplicate fieldnames")
		if d.get("field_order") != names:
			err(f"doctype {folder}: field_order does not match fields")
		ctrl = open(os.path.join(path, f"{folder}.py")).read()
		if f"class {d['name'].replace(' ', '')}(Document)" not in ctrl:
			err(f"doctype {folder}: controller class name mismatch")
		if not d.get("istable") and not d.get("permissions"):
			err(f"doctype {folder}: no permissions")
	for name, (folder, d) in specs.items():
		for f in d["fields"]:
			if f["fieldtype"] in ("Link", "Table") and f.get("options"):
				target = f["options"]
				if target not in specs and target not in CORE:
					err(f"doctype {folder}.{f['fieldname']}: unknown target {target}")
				if f["fieldtype"] == "Table" and target in specs and not specs[target][1].get("istable"):
					err(f"doctype {folder}.{f['fieldname']}: {target} is not a child table")
			if f["fieldtype"] == "Dynamic Link" and f.get("options") not in [x["fieldname"] for x in d["fields"]]:
				err(f"doctype {folder}.{f['fieldname']}: dynamic link source missing")
			if f.get("fetch_from"):
				src = f["fetch_from"].split(".")[0]
				if src not in [x["fieldname"] for x in d["fields"]]:
					err(f"doctype {folder}.{f['fieldname']}: fetch_from source {src} missing")
		if d.get("title_field") and d["title_field"] not in [x["fieldname"] for x in d["fields"]]:
			err(f"doctype {folder}: title_field missing")
		if d.get("is_submittable") and "amended_from" not in [x["fieldname"] for x in d["fields"]]:
			err(f"doctype {folder}: submittable without amended_from")
	return specs


def _resolve(dotted):
	parts = dotted.split(".")
	mod_path = os.path.join(ROOT, *parts[:-1]) + ".py"
	if not os.path.exists(mod_path):
		return False
	tree = ast.parse(open(mod_path).read())
	return any(isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name == parts[-1] for n in tree.body)


def check_hooks():
	tree = ast.parse(open(os.path.join(PKG, "hooks.py")).read())
	hooks = {}
	for node in tree.body:
		if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
			try:
				hooks[node.targets[0].id] = ast.literal_eval(node.value)
			except ValueError:
				pass
	for key in ("after_install", "after_migrate"):
		if not _resolve(hooks[key]):
			err(f"hooks.{key}: {hooks[key]} not found")
	for dt, ev in hooks.get("doc_events", {}).items():
		for e, path in ev.items():
			if not _resolve(path):
				err(f"hooks.doc_events {dt}.{e}: {path} not found")
	for freq, paths in hooks.get("scheduler_events", {}).items():
		for path in paths:
			if not _resolve(path):
				err(f"hooks.scheduler {freq}: {path} not found")
	for dt, js in hooks.get("doctype_js", {}).items():
		if not os.path.exists(os.path.join(PKG, js)):
			err(f"hooks.doctype_js {dt}: {js} missing")
	for css in hooks.get("app_include_css", []):
		if not os.path.exists(os.path.join(PKG, "public", css.split("/neotec_signal/", 1)[1])):
			err(f"hooks.app_include_css: {css} missing")


def check_js_calls():
	"""Every neotec_signal.* method called from JS must be a whitelisted function."""
	for base, _d, files in os.walk(PKG):
		for f in files:
			if not f.endswith(".js"):
				continue
			for m in re.findall(r'"(neotec_signal\.(?:api|services\.\w+)\.\w+)"', open(os.path.join(base, f)).read()):
				parts = m.split(".")
				src = open(os.path.join(ROOT, *parts[:-1]) + ".py").read()
				if not re.search(r"@frappe\.whitelist\(\)\s*\ndef " + parts[-1] + r"\(", src):
					err(f"{f}: {m} is not a whitelisted function")
			for m in re.findall(r'frm\.call\("(\w+)"', open(os.path.join(base, f)).read()):
				found = False
				for b2, _d2, f2s in os.walk(os.path.join(MOD, "doctype")):
					for f2 in f2s:
						if f2.endswith(".py") and re.search(r"@frappe\.whitelist\(\)\s*\n\s*def " + m + r"\(", open(os.path.join(b2, f2)).read()):
							found = True
				if not found:
					err(f"{f}: frm.call('{m}') has no whitelisted controller method")


def check_other():
	for p in ("page/signal_cockpit/signal_cockpit.json", "workspace/neotec_signal/neotec_signal.json"):
		json.load(open(os.path.join(MOD, p)))
	with open(os.path.join(PKG, "translations", "ar.csv"), encoding="utf-8") as fh:
		for i, row in enumerate(csv.reader(fh)):
			if len(row) != 3:
				err(f"ar.csv line {i + 1}: expected 3 columns")
	for base, _d, files in os.walk(ROOT):
		if "/." in base or "__pycache__" in base:
			continue
		for f in files:
			if f == "verify_tree.py" or not f.endswith((".py", ".js", ".json", ".md", ".csv", ".css", ".toml", ".txt")):
				continue
			text = open(os.path.join(base, f), encoding="utf-8", errors="ignore").read()
			m = BANNED.search(text)
			if m:
				err(f"{os.path.relpath(os.path.join(base, f), ROOT)}: third-party name '{m.group(0)}'")


def main():
	check_python()
	specs = check_doctypes()
	check_hooks()
	check_js_calls()
	check_other()
	if errors:
		print("verify_tree: FAILED")
		for e in errors:
			print(" -", e)
		sys.exit(1)
	print(f"verify_tree: OK ({len(specs)} doctypes)")


if __name__ == "__main__":
	main()
