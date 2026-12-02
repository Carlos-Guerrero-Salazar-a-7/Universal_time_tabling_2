"""
Primary Optimization Engine (R2): OR-Tools CP-SAT Solver.
Supports Hard Constraints, Soft Penalties (Scenarios A, B, C),
and Rescheduling Mode (I4) minimizing changes from a base schedule.
"""
from __future__ import annotations
import time
from collections import defaultdict
from typing import Dict, List, Optional, Tuple, Any
from ortools.sat.python import cp_model

from .models import (
    DAYS,
    TimetableInstance,
    Assignment,
    ScheduleSolution,
    SCENARIO_PRESETS,
)
from .validator import validate_schedule


def solve_with_cpsat(
    instance: TimetableInstance,
    scenario: str = "C",
    time_limit_sec: float = 30.0,
    reschedule_mode: bool = False,
    locked_sessions: Optional[Dict[Tuple[str, int], Tuple[str, str]]] = None,
) -> ScheduleSolution:
    """
    Solve the timetabling instance using OR-Tools CP-SAT.
    """
    t0 = time.time()
    weights = SCENARIO_PRESETS.get(scenario, SCENARIO_PRESETS["C"])
    model = cp_model.CpModel()

    slot_map = {s.slot_id: s for s in instance.timeslots}
    slots_by_day: Dict[str, List[Any]] = defaultdict(list)
    for s in instance.timeslots:
        slots_by_day[s.day].append(s)
    for d in slots_by_day:
        slots_by_day[d].sort(key=lambda x: x.block_order)

    # Precompute valid (slot_id, room_id) per course
    y: Dict[Tuple[str, str], cp_model.IntVar] = {}
    z: Dict[Tuple[str, str, str], cp_model.IntVar] = {}

    group_slot_vars: Dict[Tuple[str, str], List[cp_model.IntVar]] = defaultdict(list)
    teacher_slot_vars: Dict[Tuple[str, str], List[cp_model.IntVar]] = defaultdict(list)
    room_slot_vars: Dict[Tuple[str, str], List[cp_model.IntVar]] = defaultdict(list)

    for cid, course in instance.courses.items():
        teacher = instance.teachers.get(course.teacher_id)
        group = instance.groups.get(course.group_id)
        t_avail = set(teacher.available_slots) if teacher else {s.slot_id for s in instance.timeslots}
        g_blocked = set(group.blocked_slots) if group else set()

        # Candidate rooms
        valid_rooms = [
            rid for rid, r in instance.rooms.items()
            if (not group or r.capacity >= group.student_count)
            and (not course.requires_lab or r.room_type == "laboratorio")
        ]
        # Fallback if no lab matches
        if not valid_rooms:
            valid_rooms = list(instance.rooms.keys())

        course_y_vars = []
        for s in instance.timeslots:
            sid = s.slot_id
            if sid not in t_avail or sid in g_blocked:
                continue

            avail_rooms_for_slot = [
                rid for rid in valid_rooms if sid in instance.rooms[rid].available_slots
            ]
            if not avail_rooms_for_slot:
                continue

            y_var = model.NewBoolVar(f"y_{cid}_{sid}")
            y[(cid, sid)] = y_var
            course_y_vars.append(y_var)
            group_slot_vars[(course.group_id, sid)].append(y_var)
            teacher_slot_vars[(course.teacher_id, sid)].append(y_var)

            z_vars_here = []
            for rid in avail_rooms_for_slot:
                z_var = model.NewBoolVar(f"z_{cid}_{sid}_{rid}")
                z[(cid, sid, rid)] = z_var
                z_vars_here.append(z_var)
                room_slot_vars[(rid, sid)].append(z_var)

            model.Add(sum(z_vars_here) == y_var)

        # H7: Exact hours coverage
        if len(course_y_vars) >= course.hours_per_week:
            model.Add(sum(course_y_vars) == course.hours_per_week)
        else:
            # Soft fallback if overconstrained
            model.Add(sum(course_y_vars) <= course.hours_per_week)

    # H1, H2, H3: No overlaps
    for key, vars_list in group_slot_vars.items():
        if len(vars_list) > 1:
            model.Add(sum(vars_list) <= 1)
    for key, vars_list in teacher_slot_vars.items():
        if len(vars_list) > 1:
            model.Add(sum(vars_list) <= 1)
    for key, vars_list in room_slot_vars.items():
        if len(vars_list) > 1:
            model.Add(sum(vars_list) <= 1)

    # Hard locks if provided
    if locked_sessions:
        for (cid, _idx), (sid, rid) in locked_sessions.items():
            if (cid, sid, rid) in z:
                model.Add(z[(cid, sid, rid)] == 1)

    # Soft objective terms
    penalty_terms: List[cp_model.LinearExpr] = []

    # S1: Student gaps per group-day
    for gid in instance.groups:
        g_courses = [cid for cid, c in instance.courses.items() if c.group_id == gid]
        day_loads = []
        for d in DAYS:
            d_slots = slots_by_day.get(d, [])
            if not d_slots:
                continue
            occ_vars = []
            for s in d_slots:
                occ = model.NewBoolVar(f"g_occ_{gid}_{s.slot_id}")
                vars_here = [y[(cid, s.slot_id)] for cid in g_courses if (cid, s.slot_id) in y]
                if vars_here:
                    model.Add(occ == sum(vars_here))
                else:
                    model.Add(occ == 0)
                occ_vars.append((s.block_order, occ))

            load = model.NewIntVar(0, len(d_slots), f"g_load_{gid}_{d}")
            model.Add(load == sum(v for _, v in occ_vars))
            day_loads.append(load)

            has_any = model.NewBoolVar(f"g_any_{gid}_{d}")
            model.Add(load >= 1).OnlyEnforceIf(has_any)
            model.Add(load == 0).OnlyEnforceIf(has_any.Not())

            max_ord = max(o for o, _ in occ_vars)
            min_ord_var = model.NewIntVar(0, max_ord, f"g_min_{gid}_{d}")
            max_ord_var = model.NewIntVar(0, max_ord, f"g_max_{gid}_{d}")
            for o, occ in occ_vars:
                model.Add(min_ord_var <= o).OnlyEnforceIf(occ)
                model.Add(max_ord_var >= o).OnlyEnforceIf(occ)
            gap = model.NewIntVar(0, max_ord + 1, f"g_gap_{gid}_{d}")
            model.Add(gap >= max_ord_var - min_ord_var + 1 - load).OnlyEnforceIf(has_any)
            model.Add(gap == 0).OnlyEnforceIf(has_any.Not())
            penalty_terms.append(gap * weights.student_gap_weight)

            # H8: Max 8 hours inside the institution per day
            model.Add(max_ord_var - min_ord_var + 1 <= weights.max_institution_hours).OnlyEnforceIf(has_any)

            # First/Second hour start rule: force 1st available hour, fallback to 2nd
            g_obj = instance.groups[gid]
            shift_start = 7 if g_obj.shift == "vespertino" else 0
            g_blocked = set(g_obj.blocked_slots)
            avail_occ = [(o, occ) for o, occ in occ_vars if o >= shift_start and f"{d}_B{o+1:02d}" not in g_blocked]
            if avail_occ:
                first_occ = avail_occ[0][1]
                miss_first = model.NewBoolVar(f"g_miss1_{gid}_{d}")
                model.Add(miss_first + first_occ >= 1).OnlyEnforceIf(has_any)
                model.Add(miss_first == 0).OnlyEnforceIf(has_any.Not())
                penalty_terms.append(miss_first * weights.first_hour_miss_weight)
                if len(avail_occ) > 1:
                    second_occ = avail_occ[1][1]
                    late_start = model.NewBoolVar(f"g_late_{gid}_{d}")
                    model.Add(late_start + first_occ + second_occ >= 1).OnlyEnforceIf(has_any)
                    model.Add(late_start == 0).OnlyEnforceIf(has_any.Not())
                    penalty_terms.append(late_start * weights.late_start_weight)

        # S5: Daily balance spread, excess spread (>1), and deviation from daily average
        if day_loads:
            max_l = model.NewIntVar(0, 14, f"g_maxl_{gid}")
            min_l = model.NewIntVar(0, 14, f"g_minl_{gid}")
            model.AddMaxEquality(max_l, day_loads)
            model.AddMinEquality(min_l, day_loads)
            spread = model.NewIntVar(0, 14, f"g_spread_{gid}")
            model.Add(spread == max_l - min_l)
            penalty_terms.append(spread * weights.daily_balance_weight)

            spread_exc = model.NewIntVar(0, 14, f"g_spread_exc_{gid}")
            model.Add(spread_exc >= spread - 1)
            penalty_terms.append(spread_exc * weights.daily_balance_weight)

            total_g_hours = sum(instance.courses[cid].hours_per_week for cid in g_courses)
            for d_idx, load_var in enumerate(day_loads):
                diff_var = model.NewIntVar(-14 * len(DAYS), 14 * len(DAYS), f"g_diff_{gid}_{d_idx}")
                model.Add(diff_var == len(DAYS) * load_var - total_g_hours)
                abs_dev = model.NewIntVar(0, 14 * len(DAYS), f"g_absdev_{gid}_{d_idx}")
                model.AddAbsEquality(abs_dev, diff_var)
                penalty_terms.append(abs_dev * weights.daily_avg_deviation_weight)

    # S2 & S3: Teacher gaps and excessive daily hours
    for tid, teacher in instance.teachers.items():
        t_courses = [cid for cid, c in instance.courses.items() if c.teacher_id == tid]
        if not t_courses:
            continue
        for d in DAYS:
            d_slots = slots_by_day.get(d, [])
            if not d_slots:
                continue
            occ_vars = []
            for s in d_slots:
                occ = model.NewBoolVar(f"t_occ_{tid}_{s.slot_id}")
                vars_here = [y[(cid, s.slot_id)] for cid in t_courses if (cid, s.slot_id) in y]
                if vars_here:
                    model.Add(occ == sum(vars_here))
                else:
                    model.Add(occ == 0)
                occ_vars.append((s.block_order, occ))

            load = model.NewIntVar(0, len(d_slots), f"t_load_{tid}_{d}")
            model.Add(load == sum(v for _, v in occ_vars))

            # S3: excessive daily
            exc = model.NewIntVar(0, len(d_slots), f"t_exc_{tid}_{d}")
            model.Add(exc >= load - teacher.max_daily_hours)
            penalty_terms.append(exc * weights.excessive_daily_weight)

            # S2: teacher gaps
            has_any = model.NewBoolVar(f"t_any_{tid}_{d}")
            model.Add(load >= 1).OnlyEnforceIf(has_any)
            model.Add(load == 0).OnlyEnforceIf(has_any.Not())
            max_ord = max(o for o, _ in occ_vars)
            min_ord_var = model.NewIntVar(0, max_ord, f"t_min_{tid}_{d}")
            max_ord_var = model.NewIntVar(0, max_ord, f"t_max_{tid}_{d}")
            for o, occ in occ_vars:
                model.Add(min_ord_var <= o).OnlyEnforceIf(occ)
                model.Add(max_ord_var >= o).OnlyEnforceIf(occ)
            gap = model.NewIntVar(0, max_ord + 1, f"t_gap_{tid}_{d}")
            model.Add(gap >= max_ord_var - min_ord_var + 1 - load).OnlyEnforceIf(has_any)
            model.Add(gap == 0).OnlyEnforceIf(has_any.Not())
            penalty_terms.append(gap * weights.teacher_gap_weight)

            # H8: Max 8 hours inside the institution per day for teacher
            model.Add(max_ord_var - min_ord_var + 1 <= weights.max_institution_hours).OnlyEnforceIf(has_any)

    # S4 & H9: Daily distribution (H9: >=1/day mandatory if hours >= 6; soft if == 5; double only if >= 6) + Split-course penalty
    for cid, course in instance.courses.items():
        allowed_per_day = 2 if course.hours_per_week >= 6 else 1
        for d in DAYS:
            d_slots = slots_by_day.get(d, [])
            d_occ = [(s.block_order, y[(cid, s.slot_id)]) for s in d_slots if (cid, s.slot_id) in y]
            d_vars = [v for _, v in d_occ]
            c_load = model.NewIntVar(0, max(1, len(d_vars)), f"c_load_{cid}_{d}")
            model.Add(c_load == sum(d_vars))

            # H9: Mandatory at least 1 session per day if hours_per_week >= 6
            if course.hours_per_week >= 6:
                model.Add(c_load >= 1)
            elif course.hours_per_week == len(DAYS) and d_vars:
                miss_day = model.NewBoolVar(f"c_missday_{cid}_{d}")
                model.Add(c_load + miss_day >= 1)
                penalty_terms.append(miss_day * weights.consecutive_excess_weight)

            if not d_vars:
                continue

            # Double session only allowed for >= 6 hrs; max 1/day for < 6 hrs
            if len(d_vars) > allowed_per_day:
                exc_c = model.NewIntVar(0, len(d_vars), f"c_exc_{cid}_{d}")
                model.Add(exc_c >= c_load - allowed_per_day)
                penalty_terms.append(exc_c * weights.consecutive_excess_weight)

            # Castigo por clases salteadas (same course split at different points of the same day)
            if len(d_occ) >= 2:
                has_c = model.NewBoolVar(f"c_has_{cid}_{d}")
                model.Add(c_load >= 1).OnlyEnforceIf(has_c)
                model.Add(c_load == 0).OnlyEnforceIf(has_c.Not())
                max_oc = max(o for o, _ in d_occ)
                min_oc_v = model.NewIntVar(0, max_oc, f"c_min_{cid}_{d}")
                max_oc_v = model.NewIntVar(0, max_oc, f"c_max_{cid}_{d}")
                for o, v in d_occ:
                    model.Add(min_oc_v <= o).OnlyEnforceIf(v)
                    model.Add(max_oc_v >= o).OnlyEnforceIf(v)
                split_gap = model.NewIntVar(0, max_oc + 1, f"c_split_{cid}_{d}")
                model.Add(split_gap >= max_oc_v - min_oc_v + 1 - c_load).OnlyEnforceIf(has_c)
                model.Add(split_gap == 0).OnlyEnforceIf(has_c.Not())
                penalty_terms.append(split_gap * weights.split_course_penalty_weight)

        # ── S7: Misma hora (block_id) todos los días del curso ──────────────
        # Estrategia: cada bloque b que el curso USE activa u_b.
        # El costo es (num_bloques_distintos_usados - 1) × peso,
        # de modo que usar un único bloque tiene costo 0 y cada bloque
        # adicional añade un castigo alto.
        block_ids = sorted({s.block_id for s in instance.timeslots})
        u_b_vars_for_course = []
        for bid in block_ids:
            b_day_vars = [y[(cid, f"{d}_{bid}")] for d in DAYS if (cid, f"{d}_{bid}") in y]
            if not b_day_vars:
                continue
            u_b = model.NewBoolVar(f"c_ub_{cid}_{bid}")
            # u_b = 1  ⟺  al menos un día de este curso cae en este bloque
            model.AddMaxEquality(u_b, b_day_vars)
            u_b_vars_for_course.append(u_b)

        if len(u_b_vars_for_course) > 1:
            # total_blocks_used = Σ u_b  ≥ 1
            total_blocks_used = model.NewIntVar(1, len(u_b_vars_for_course), f"c_nblocks_{cid}")
            model.Add(total_blocks_used == sum(u_b_vars_for_course))
            # Penalizar cada bloque adicional más allá del primero
            extra_blocks = model.NewIntVar(0, len(u_b_vars_for_course) - 1, f"c_xblocks_{cid}")
            model.Add(extra_blocks >= total_blocks_used - 1)
            penalty_terms.append(extra_blocks * weights.same_hour_consistency_weight)

        # ── S8: Mismo salón todos los días del curso ─────────────────────
        # Recopilar todos los room_ids válidos para este curso
        course_room_ids = sorted({
            rid for (_cid, _sid, rid) in z if _cid == cid
        })
        for rid in course_room_ids:
            # r_day_used[d] = 1 iff course uses room rid on day d
            r_day_vars = [z[(cid, f"{d}_{bid2}", rid)]
                          for bid2 in block_ids
                          for d in DAYS
                          if (cid, f"{d}_{bid2}", rid) in z]
            if not r_day_vars:
                continue
            u_r = model.NewBoolVar(f"c_ur_{cid}_{rid}")
            model.AddMaxEquality(u_r, r_day_vars)
            # u_r contribuye con un castigo proporcional al número de aulas distintas usadas
            penalty_terms.append(u_r * weights.same_room_consistency_weight)

        # Prefer placing classes from the English block downwards (penalize above English)
        g_obj = instance.groups.get(course.group_id)
        if g_obj and g_obj.blocked_slots:
            eng_ords = [slot_map[s].block_order for s in g_obj.blocked_slots if s in slot_map and slot_map[s].block_order < 7]
            if eng_ords:
                min_eng = min(eng_ords)
                for s in instance.timeslots:
                    if s.block_order < min_eng and (cid, s.slot_id) in y:
                        penalty_terms.append(y[(cid, s.slot_id)] * weights.above_english_penalty_weight)

    # S6: Approved preferences
    for p in instance.preferences:
        if p.human_review_status != "approved":
            continue
        t_courses = [cid for cid, c in instance.courses.items() if c.teacher_id == p.teacher_id]
        if not t_courses:
            continue
        if p.pref_type == "avoid_slot":
            for sid in p.target_slots:
                for cid in t_courses:
                    if (cid, sid) in y:
                        penalty_terms.append(y[(cid, sid)] * weights.preference_violation_weight)
        elif p.pref_type == "avoid_day":
            for d in p.target_slots:
                for s in slots_by_day.get(d, []):
                    for cid in t_courses:
                        if (cid, s.slot_id) in y:
                            penalty_terms.append(y[(cid, s.slot_id)] * weights.preference_violation_weight)

    # I4 Rescheduling stability: reward keeping base_assignments
    base_list = instance.metadata.get("base_assignments")
    if reschedule_mode and base_list:
        # Group base slots by course_id
        base_by_course: Dict[str, List[Tuple[str, str]]] = defaultdict(list)
        for b in base_list:
            base_by_course[b["course_id"]].append((b["slot_id"], b["room_id"]))
        for cid, sr_list in base_by_course.items():
            for sid, rid in sr_list:
                if (cid, sid, rid) in z:
                    # Penalize NOT keeping (cid, sid, rid)
                    penalty_terms.append((1 - z[(cid, sid, rid)]) * weights.reschedule_change_weight)

    if penalty_terms:
        model.Minimize(sum(penalty_terms))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = time_limit_sec
    solver.parameters.num_search_workers = 4

    status_code = solver.Solve(model)
    elapsed = round(time.time() - t0, 3)

    status_name = solver.StatusName(status_code)
    assignments: List[Assignment] = []
    if status_code in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        course_idx: Dict[str, int] = defaultdict(int)
        for (cid, sid, rid), z_var in z.items():
            if solver.Value(z_var) == 1:
                idx = course_idx[cid]
                course_idx[cid] += 1
                assignments.append(Assignment(course_id=cid, session_idx=idx, slot_id=sid, room_id=rid))

    sol = ScheduleSolution(
        instance_id=instance.instance_id,
        solver_name="CP-SAT (OR-Tools)",
        scenario=scenario,
        assignments=assignments,
        solve_time_sec=elapsed,
        status=status_name,
    )
    sol.validation_report = validate_schedule(instance, sol, scenario=scenario)
    return sol
