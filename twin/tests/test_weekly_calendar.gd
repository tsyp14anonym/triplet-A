extends SceneTree
## The weekly calendar of the society: schools are closed on Saturday and Sunday, the building and outdoor trades rest on Sunday, everyone else
## works all week; every agenda stays whole (no overlap, no reversal) on every day of three weeks.
##     godot --headless --path src --script ../tests/test_weekly_calendar.gd
const SocietyKernel := preload("res://scripts/society_kernel.gd")
var failures := 0
func _initialize() -> void:
	call_deferred("_run")
func _check(ok: bool, text: String) -> void:
	print(("PASS " if ok else "FAIL ") + text)
	if not ok:
		failures += 1
func _run() -> void:
	var kernel := SocietyKernel.new()
	root.add_child(kernel)
	kernel.bootstrap([], 200, 80, 760911)
	var school_days := {}
	var rest_trade_days := {}
	var trade_work_days := {}
	var service_rest_days := 0
	for day in 21:
		var weekday := day % 7
		for citizen_id in kernel._population:
			var citizen: Dictionary = kernel._population[citizen_id]
			var purposes := {}
			for activity in citizen.agenda:
				purposes[str(activity.purpose)] = true
			if str(citizen.employment_status) == "student":
				var has_school := purposes.has("education")
				school_days[weekday] = bool(school_days.get(weekday, false)) or has_school
				if weekday >= 5:
					_check_once("students have no school on weekday %d" % weekday, not has_school)
			elif str(citizen.employment_status) == "employed":
				var works := purposes.has("paid_work")
				var role := str(citizen.occupation_key)
				if kernel.ROLE_REST_DAYS.has(role):
					if weekday == 6:
						_check_once("%s rests on Sunday" % role, not works)
					else:
						trade_work_days[role] = bool(trade_work_days.get(role, false)) or works
				elif not works:
					service_rest_days += 1
		kernel.advance_simulation_minutes(24.0 * 60.0)
	_check(bool(school_days.get(0, false)) and bool(school_days.get(4, false)), "schools meet on weekdays")
	_check(not bool(school_days.get(5, false)) and not bool(school_days.get(6, false)), "schools are closed on Saturday and Sunday")
	_check(service_rest_days == 0, "the all-week services never lose their staff to a rest day (%d)" % service_rest_days)
	for role in kernel.ROLE_REST_DAYS:
		if int(kernel.get_debug_summary().get("population", 0)) > 0:
			pass
	_check(kernel.validate_invariants().is_empty(), "agendas stay whole over three weeks: %s" % str(kernel.validate_invariants().slice(0, 3)))
	print("WEEKLY CALENDAR TEST ", "PASSED" if failures == 0 else "FAILED (%d)" % failures)
	quit(1 if failures > 0 else 0)
var _seen := {}
func _check_once(text: String, ok: bool) -> void:
	if not _seen.has(text):
		_seen[text] = true
		_check(ok, text)
	elif not ok:
		_check(false, text)
