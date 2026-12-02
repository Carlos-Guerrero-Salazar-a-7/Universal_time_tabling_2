"""
Official Immutable Validator (Árbitro del Sistema) for Universal Time Tabling.
Audits any ScheduleSolution regardless of the algorithm that produced it.
"""
from __future__ import annotations
from collections import defaultdict
from typing import Dict, List, Any, Optional

from .models import (
    DAYS,
    TimetableInstance,
    ScheduleSolution,
    ScenarioWeights,
    SCENARIO_PRESETS,
)


def validate_schedule(
    instance: TimetableInstance,
    solution: ScheduleSolution,
    scenario: str = "C",
) -> Dict[str, Any]:
    """
    Immutable audit of a ScheduleSolution against a TimetableInstance.
    Returns a detailed dictionary with hard_violations, soft_penalty, metrics, and conflict_details.
    """
    weights: ScenarioWeights = SCENARIO_PRESETS.get(scenario, SCENARIO_PRESETS["C"])
    slot_map = {s.slot_id: s for s in instance.timeslots}

    hard_counts = {
        "H1_teacher_overlap": 0,
        "H2_group_overlap": 0,
        "H3_room_overlap": 0,
        "H4_teacher_availability": 0,
        "H5_group_blocked": 0,
        "H6_room_constraint": 0,
        "H7_coverage_mismatch": 0,
        "H8_institution_8h_limit": 0,
        "H9_six_hour_daily_coverage": 0,
    }
    conflicts: List[Dict[str, Any]] = []

    teacher_slot: Dict[tuple, List[str]] = defaultdict(list)
    group_slot: Dict[tuple, List[str]] = defaultdict(list)
    room_slot: Dict[tuple, List[str]] = defaultdict(list)
    course_counts: Dict[str, int] = defaultdict(int)

    # Track daily block orders for groups, teachers, and courses
    group_day_orders: Dict[tuple, List[int]] = defaultdict(list)
    teacher_day_orders: Dict[tuple, List[int]] = defaultdict(list)
    course_day_counts: Dict[tuple, int] = defaultdict(int)
    course_day_orders: Dict[tuple, List[int]] = defaultdict(list)
    course_block_ids: Dict[str, set] = defaultdict(set)

    assigned_slots_by_teacher: Dict[str, set] = defaultdict(set)

    for a in solution.assignments:
        course = instance.courses.get(a.course_id)
        if not course:
            hard_counts["H7_coverage_mismatch"] += 1
            conflicts.append({"type": "H7", "detail": f"Curso inexistente: {a.course_id}"})
            continue

        course_counts[a.course_id] += 1
        slot = slot_map.get(a.slot_id)
        if not slot:
            hard_counts["H6_room_constraint"] += 1
            conflicts.append({"type": "INVALID_SLOT", "detail": f"Bloque inválido {a.slot_id} en {a.course_id}"})
            continue

        teacher = instance.teachers.get(course.teacher_id)
        group = instance.groups.get(course.group_id)
        room = instance.rooms.get(a.room_id)

        teacher_slot[(course.teacher_id, a.slot_id)].append(a.course_id)
        group_slot[(course.group_id, a.slot_id)].append(a.course_id)
        room_slot[(a.room_id, a.slot_id)].append(a.course_id)

        group_day_orders[(course.group_id, slot.day)].append(slot.block_order)
        teacher_day_orders[(course.teacher_id, slot.day)].append(slot.block_order)
        course_day_counts[(a.course_id, slot.day)] += 1
        course_day_orders[(a.course_id, slot.day)].append(slot.block_order)
        course_block_ids[a.course_id].add(slot.block_id)
        assigned_slots_by_teacher[course.teacher_id].add(a.slot_id)

        # H4: Teacher availability
        if teacher and a.slot_id not in teacher.available_slots:
            hard_counts["H4_teacher_availability"] += 1
            conflicts.append({
                "type": "H4_teacher_availability",
                "teacher_id": teacher.teacher_id,
                "teacher": teacher.name,
                "slot_id": a.slot_id,
                "course_id": a.course_id,
                "detail": f"Docente {teacher.name} no disponible en {a.slot_id} ({course.subject_name})",
            })

        # H5: Group blocked slots (English / shared ISA/IM)
        if group and a.slot_id in group.blocked_slots:
            hard_counts["H5_group_blocked"] += 1
            reason = group.blocked_reasons.get(a.slot_id, "Franja bloqueada")
            conflicts.append({
                "type": "H5_group_blocked",
                "group_id": group.group_id,
                "group": group.name,
                "slot_id": a.slot_id,
                "course_id": a.course_id,
                "detail": f"Grupo {group.name} bloqueado en {a.slot_id} ({reason})",
            })

        # H6: Room availability, capacity, and lab requirement
        if not room:
            hard_counts["H6_room_constraint"] += 1
            conflicts.append({"type": "H6_room_missing", "detail": f"Aula inexistente {a.room_id}"})
        else:
            if a.slot_id not in room.available_slots:
                hard_counts["H6_room_constraint"] += 1
                conflicts.append({
                    "type": "H6_room_unavailable",
                    "room_id": room.room_id,
                    "slot_id": a.slot_id,
                    "detail": f"Aula {room.name} no disponible en {a.slot_id}",
                })
            if group and room.capacity < group.student_count:
                hard_counts["H6_room_constraint"] += 1
                conflicts.append({
                    "type": "H6_room_capacity",
                    "room_id": room.room_id,
                    "detail": f"Capacidad insuficiente en {room.name} ({room.capacity} < {group.student_count})",
                })
            if course.requires_lab and room.room_type != "laboratorio":
                hard_counts["H6_room_constraint"] += 1
                conflicts.append({
                    "type": "H6_lab_required",
                    "room_id": room.room_id,
                    "course_id": a.course_id,
                    "detail": f"{course.subject_name} requiere laboratorio, asignada a {room.name}",
                })

    # H1, H2, H3: Overlaps
    for (tid, sid), cids in teacher_slot.items():
        if len(cids) > 1:
            hard_counts["H1_teacher_overlap"] += len(cids) - 1
            tname = instance.teachers[tid].name if tid in instance.teachers else tid
            conflicts.append({
                "type": "H1_teacher_overlap",
                "teacher_id": tid,
                "slot_id": sid,
                "detail": f"Traslape docente {tname} en {sid}: {', '.join(cids)}",
            })

    for (gid, sid), cids in group_slot.items():
        if len(cids) > 1:
            hard_counts["H2_group_overlap"] += len(cids) - 1
            gname = instance.groups[gid].name if gid in instance.groups else gid
            conflicts.append({
                "type": "H2_group_overlap",
                "group_id": gid,
                "slot_id": sid,
                "detail": f"Traslape grupo {gname} en {sid}: {', '.join(cids)}",
            })

    for (rid, sid), cids in room_slot.items():
        if len(cids) > 1:
            hard_counts["H3_room_overlap"] += len(cids) - 1
            conflicts.append({
                "type": "H3_room_overlap",
                "room_id": rid,
                "slot_id": sid,
                "detail": f"Traslape aula {rid} en {sid}: {', '.join(cids)}",
            })

    # H7: Coverage
    for cid, course in instance.courses.items():
        cnt = course_counts.get(cid, 0)
        if cnt != course.hours_per_week:
            diff = abs(course.hours_per_week - cnt)
            hard_counts["H7_coverage_mismatch"] += diff
            conflicts.append({
                "type": "H7_coverage_mismatch",
                "course_id": cid,
                "detail": f"Cobertura incorrecta en {course.subject_name} ({course.group_id}): {cnt}/{course.hours_per_week} hrs",
            })

    total_hard = sum(hard_counts.values())

    # Soft constraints & H8 (8h institution span limit)
    student_gaps = 0
    first_hour_misses = 0
    late_start_violations = 0
    max_inst_h = weights.max_institution_hours

    for (gid, day), orders in group_day_orders.items():
        if len(orders) >= 2:
            span = max(orders) - min(orders) + 1
            unique_orders = len(set(orders))
            student_gaps += max(0, span - unique_orders)
            if span > max_inst_h:
                hard_counts["H8_institution_8h_limit"] += (span - max_inst_h)
                gname = instance.groups[gid].name if gid in instance.groups else gid
                conflicts.append({
                    "type": "H8_institution_8h_limit",
                    "group_id": gid,
                    "day": day,
                    "detail": f"Grupo {gname} excede 8h en la institución el {day} (estancia={span} bloques).",
                })
        if orders:
            g = instance.groups.get(gid)
            shift_start = 7 if (g and g.shift == "vespertino") else 0
            g_blocked = set(g.blocked_slots) if g else set()
            day_avail_orders = sorted(
                s.block_order for s in instance.timeslots
                if s.day == day and s.block_order >= shift_start and s.slot_id not in g_blocked
            )
            if day_avail_orders:
                first_ord = day_avail_orders[0]
                second_ord = day_avail_orders[1] if len(day_avail_orders) > 1 else first_ord
                actual_start = min(orders)
                if actual_start > second_ord:
                    late_start_violations += 1
                elif actual_start > first_ord:
                    first_hour_misses += 1

    teacher_gaps = 0
    excessive_daily_teacher = 0
    for (tid, day), orders in teacher_day_orders.items():
        if len(orders) >= 2:
            span = max(orders) - min(orders) + 1
            unique_orders = len(set(orders))
            teacher_gaps += max(0, span - unique_orders)
            if span > max_inst_h:
                hard_counts["H8_institution_8h_limit"] += (span - max_inst_h)
                tname = instance.teachers[tid].name if tid in instance.teachers else tid
                conflicts.append({
                    "type": "H8_institution_8h_limit",
                    "teacher_id": tid,
                    "day": day,
                    "detail": f"Docente {tname} excede 8h en la institución el {day} (estancia={span} bloques).",
                })
        teacher = instance.teachers.get(tid)
        max_h = teacher.max_daily_hours if teacher else 6
        if len(orders) > max_h:
            excessive_daily_teacher += len(orders) - max_h

    consecutive_excess = 0
    split_course_gaps = 0
    daily_coverage_misses = 0
    same_hour_inconsistency = 0
    same_room_inconsistency = 0
    above_english_violations = 0

    # Track rooms used per course (to measure room consistency)
    course_rooms: Dict[str, set] = defaultdict(set)
    for a in solution.assignments:
        course_rooms[a.course_id].add(a.room_id)

    for cid, course in instance.courses.items():
        allowed_per_day = 2 if course.hours_per_week >= 6 else 1
        # same-hour: how many distinct block_ids does this course occupy?
        used_blocks = len(course_block_ids.get(cid, set()))
        # Ideal: 1 block_id (all sessions at the same hour).
        # For courses with 2 sessions/day (>=6h) ideal is still 1 block_id.
        if used_blocks > 1:
            same_hour_inconsistency += used_blocks - 1
        # same-room: how many distinct rooms does this course use across the week?
        used_rooms = len(course_rooms.get(cid, set()))
        if used_rooms > 1:
            same_room_inconsistency += used_rooms - 1
        for d in DAYS:
            cnt = course_day_counts.get((cid, d), 0)
            if cnt > allowed_per_day:
                consecutive_excess += cnt - allowed_per_day
            if course.hours_per_week >= 6 and cnt == 0:
                hard_counts["H9_six_hour_daily_coverage"] += 1
                conflicts.append({
                    "type": "H9_six_hour_daily_coverage",
                    "course_id": cid,
                    "day": d,
                    "detail": (
                        f"Materia de {course.hours_per_week}h ({course.subject_name} - {course.group_id}) "
                        f"sin clase el día {d} (requiere al menos 1 clase diaria)."
                    ),
                })
            elif course.hours_per_week == len(DAYS) and cnt == 0:
                daily_coverage_misses += 1
            orders_c = course_day_orders.get((cid, d), [])
            if len(orders_c) >= 2:
                span_c = max(orders_c) - min(orders_c) + 1
                split_course_gaps += max(0, span_c - len(set(orders_c)))

    # Check sessions placed above English block (should start from English downwards)
    for (gid, day), orders in group_day_orders.items():
        g = instance.groups.get(gid)
        if g and g.blocked_slots:
            eng_orders = [
                slot_map[s].block_order for s in g.blocked_slots
                if s in slot_map and slot_map[s].day == day and slot_map[s].block_order < 7
            ]
            if eng_orders:
                min_eng = min(eng_orders)
                above_english_violations += sum(1 for o in orders if o < min_eng)

    # Daily balance per group (spread, excess spread > 1, and deviation from daily average)
    daily_balance_dev = 0
    daily_balance_excess = 0
    daily_avg_dev = 0
    for gid in instance.groups:
        day_loads = [len(group_day_orders.get((gid, d), [])) for d in DAYS]
        if any(day_loads):
            sp = max(day_loads) - min(day_loads)
            daily_balance_dev += sp
            daily_balance_excess += max(0, sp - 1)
            total_g_hours = sum(c.hours_per_week for c in instance.courses.values() if c.group_id == gid)
            daily_avg_dev += sum(abs(len(DAYS) * l - total_g_hours) for l in day_loads)

    # Preferences (only approved)
    approved_prefs = [p for p in instance.preferences if p.human_review_status == "approved"]
    pref_violations = 0
    pref_fulfilled = 0
    for p in approved_prefs:
        t_slots = assigned_slots_by_teacher.get(p.teacher_id, set())
        violated = False
        if p.pref_type == "avoid_slot":
            if any(s in t_slots for s in p.target_slots):
                violated = True
        elif p.pref_type == "avoid_day":
            if any(s.startswith(d + "_") for d in p.target_slots for s in t_slots):
                violated = True
        elif p.pref_type == "prefer_slot":
            if p.target_slots and not any(s in t_slots for s in p.target_slots):
                violated = True
        elif p.pref_type == "max_daily_hours" and p.value is not None:
            for d in DAYS:
                if len(teacher_day_orders.get((p.teacher_id, d), [])) > p.value:
                    violated = True
                    break
        if violated:
            pref_violations += 1
        else:
            pref_fulfilled += 1

    pref_pct = (100.0 * pref_fulfilled / len(approved_prefs)) if approved_prefs else 100.0

    # Stability (for I4 rescheduling)
    stability_changes = 0
    base_list = instance.metadata.get("base_assignments")
    if base_list:
        base_map = {(b["course_id"], b["session_idx"]): (b["slot_id"], b["room_id"]) for b in base_list}
        curr_map = {(a.course_id, a.session_idx): (a.slot_id, a.room_id) for a in solution.assignments}
        for key, val in base_map.items():
            if curr_map.get(key) != val:
                stability_changes += 1

    total_hard = sum(hard_counts.values())

    soft_penalty = (
        student_gaps * weights.student_gap_weight
        + teacher_gaps * weights.teacher_gap_weight
        + excessive_daily_teacher * weights.excessive_daily_weight
        + consecutive_excess * weights.consecutive_excess_weight
        + (daily_balance_dev + daily_balance_excess) * weights.daily_balance_weight
        + daily_avg_dev * weights.daily_avg_deviation_weight
        + pref_violations * weights.preference_violation_weight
        + first_hour_misses * weights.first_hour_miss_weight
        + late_start_violations * weights.late_start_weight
        + split_course_gaps * weights.split_course_penalty_weight
        + daily_coverage_misses * weights.consecutive_excess_weight
        + same_hour_inconsistency * weights.same_hour_consistency_weight
        + same_room_inconsistency * weights.same_room_consistency_weight
        + above_english_violations * weights.above_english_penalty_weight
    )

    return {
        "feasible": total_hard == 0,
        "total_hard_violations": total_hard,
        "hard_breakdown": hard_counts,
        "soft_penalty": soft_penalty,
        "scenario": scenario,
        "metrics": {
            "student_gaps": student_gaps,
            "teacher_gaps": teacher_gaps,
            "excessive_daily_teacher": excessive_daily_teacher,
            "consecutive_excess": consecutive_excess,
            "split_course_gaps": split_course_gaps,
            "daily_coverage_misses": daily_coverage_misses,
            "same_hour_inconsistency": same_hour_inconsistency,
            "same_room_inconsistency": same_room_inconsistency,
            "above_english_violations": above_english_violations,
            "daily_balance_spread": daily_balance_dev,
            "daily_avg_deviation": daily_avg_dev,
            "first_hour_misses": first_hour_misses,
            "late_start_violations": late_start_violations,
            "preferences_total": len(approved_prefs),
            "preferences_fulfilled": pref_fulfilled,
            "preferences_fulfilled_pct": round(pref_pct, 2),
            "stability_changes": stability_changes,
            "total_assigned_sessions": len(solution.assignments),
        },
        "conflicts": conflicts[:100],  # cap for JSON readability
    }
