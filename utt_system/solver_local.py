"""
Comparative Method 2 (R4): Local Search & Heuristic Solver.
Implements:
1. Backtracking with MRV (Minimum Remaining Values) heuristic for initial construction.
2. Conflict repair routines.
3. Hill Climbing with Random Restarts for soft penalty minimization.
"""
from __future__ import annotations
import random
import time
from collections import defaultdict
from typing import Dict, List, Tuple, Any

from .models import DAYS, TimetableInstance, Assignment, ScheduleSolution, SCENARIO_PRESETS
from .validator import validate_schedule
from .solver_ga import _valid_candidates, _build_slot_info, _fits_h8, _repair_chromosome


def solve_with_local_search(
    instance: TimetableInstance,
    scenario: str = "C",
    time_limit_sec: float = 15.0,
    restarts: int = 5,
    seed: int = 42,
) -> ScheduleSolution:
    """
    MRV constructive backtracking + conflict repair + Hill Climbing with random restarts.
    """
    t0 = time.time()
    rng = random.Random(seed)
    cands = _valid_candidates(instance)
    slot_info = _build_slot_info(instance)
    max_inst_h = SCENARIO_PRESETS.get(scenario, SCENARIO_PRESETS["C"]).max_institution_hours

    # Expand sessions and sort by MRV (fewest valid candidates first)
    sessions: List[Tuple[str, int]] = []
    for cid, c in instance.courses.items():
        for idx in range(c.hours_per_week):
            sessions.append((cid, idx))
    sessions.sort(key=lambda x: len(cands[x[0]]))

    def mrv_construct(randomize: bool = False) -> List[Tuple[str, str]]:
        used_t = set()
        used_g = set()
        used_r = set()
        g_day_orders: Dict[Tuple[str, str], List[int]] = defaultdict(list)
        t_day_orders: Dict[Tuple[str, str], List[int]] = defaultdict(list)
        c_day_counts: Dict[Tuple[str, str], int] = defaultdict(int)
        result: List[Tuple[str, str]] = [("", "")] * len(sessions)

        for i, (cid, _) in enumerate(sessions):
            c = instance.courses[cid]
            pool = list(cands[cid])
            if randomize:
                rng.shuffle(pool)

            # H9: For >=6h courses, prioritize days that don't have a session yet
            if c.hours_per_week >= 6:
                missing_days = {d for d in DAYS if c_day_counts[(cid, d)] == 0}
                if missing_days:
                    pool.sort(key=lambda sr: 0 if slot_info.get(sr[0], ("", 0))[0] in missing_days else 1)

            placed = False
            fallback_no_overlap = None
            for sid, rid in pool:
                if (c.teacher_id, sid) not in used_t and (c.group_id, sid) not in used_g and (rid, sid) not in used_r:
                    day, order = slot_info.get(sid, ("", 0))
                    if _fits_h8(g_day_orders[(c.group_id, day)], order, max_inst_h) and _fits_h8(
                        t_day_orders[(c.teacher_id, day)], order, max_inst_h
                    ):
                        result[i] = (sid, rid)
                        used_t.add((c.teacher_id, sid))
                        used_g.add((c.group_id, sid))
                        used_r.add((rid, sid))
                        if day:
                            g_day_orders[(c.group_id, day)].append(order)
                            t_day_orders[(c.teacher_id, day)].append(order)
                            c_day_counts[(cid, day)] += 1
                        placed = True
                        break
                    if fallback_no_overlap is None:
                        fallback_no_overlap = (sid, rid)

            if not placed:
                chosen = fallback_no_overlap or rng.choice(pool)
                result[i] = chosen
                sid, rid = chosen
                used_t.add((c.teacher_id, sid))
                used_g.add((c.group_id, sid))
                used_r.add((rid, sid))
                day, order = slot_info.get(sid, ("", 0))
                if day:
                    g_day_orders[(c.group_id, day)].append(order)
                    t_day_orders[(c.teacher_id, day)].append(order)
                    c_day_counts[(cid, day)] += 1

        return _repair_chromosome(
            result, sessions, instance, cands, rng, slot_info=slot_info, max_inst_h=max_inst_h
        )

    def decode(state: List[Tuple[str, str]]) -> ScheduleSolution:
        assigns = [
            Assignment(course_id=sessions[i][0], session_idx=sessions[i][1], slot_id=state[i][0], room_id=state[i][1])
            for i in range(len(sessions))
        ]
        return ScheduleSolution(
            instance_id=instance.instance_id,
            solver_name="Búsqueda Local MRV + Hill Climbing (R4)",
            scenario=scenario,
            assignments=assigns,
        )

    def eval_state(state: List[Tuple[str, str]]) -> Tuple[float, Dict[str, Any]]:
        rep = validate_schedule(instance, decode(state), scenario=scenario)
        return rep["total_hard_violations"] * 10000.0 + rep["soft_penalty"], rep

    best_state = mrv_construct(randomize=False)
    best_score, best_rep = eval_state(best_state)

    # Hill Climbing with Random Restarts
    per_restart_budget = max(1.0, (time_limit_sec - (time.time() - t0)) / max(1, restarts))
    for r_idx in range(restarts):
        if time.time() - t0 > time_limit_sec:
            break
        curr_state = mrv_construct(randomize=(r_idx > 0))
        curr_score, curr_rep = eval_state(curr_state)
        r_start = time.time()

        # Neighbor moves: relocate a session to a better (slot, room)
        no_improve = 0
        while time.time() - r_start < per_restart_budget and time.time() - t0 < time_limit_sec and no_improve < 200:
            i = rng.randrange(len(sessions))
            cid, _ = sessions[i]
            new_sr = rng.choice(cands[cid])
            if new_sr == curr_state[i]:
                no_improve += 1
                continue
            old_sr = curr_state[i]
            curr_state[i] = new_sr
            n_score, n_rep = eval_state(curr_state)
            if n_score < curr_score:
                curr_score = n_score
                curr_rep = n_rep
                no_improve = 0
                if curr_score < best_score:
                    best_score = curr_score
                    best_state = list(curr_state)
                    best_rep = curr_rep
            else:
                curr_state[i] = old_sr
                no_improve += 1

    elapsed = round(time.time() - t0, 3)
    sol = decode(best_state)
    sol.solve_time_sec = elapsed
    sol.status = "FEASIBLE" if best_rep.get("feasible") else "HEURISTIC_BEST"
    sol.validation_report = best_rep
    return sol
