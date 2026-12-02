"""
Comparative Method 1 (R3): Genetic Algorithm (Algoritmo Genético).
Chromosomal representation, crossover, mutation, conflict repair,
fitness aligned with Official Validator, and multi-run (10 runs) benchmarking.
"""
from __future__ import annotations
import math
import random
import time
from collections import defaultdict
from typing import Dict, List, Tuple, Any

from .models import DAYS, TimetableInstance, Assignment, ScheduleSolution, SCENARIO_PRESETS
from .validator import validate_schedule


def _build_slot_info(instance: TimetableInstance) -> Dict[str, Tuple[str, int]]:
    """Map slot_id -> (day, block_order)."""
    return {s.slot_id: (s.day, s.block_order) for s in instance.timeslots}


def _fits_h8(orders: List[int], new_order: int, max_inst_h: int) -> bool:
    """Return True if adding new_order keeps daily span <= max_inst_h."""
    if not orders:
        return True
    lo = min(min(orders), new_order)
    hi = max(max(orders), new_order)
    return (hi - lo + 1) <= max_inst_h


def _build_session_list(instance: TimetableInstance) -> List[Tuple[str, int]]:
    sessions: List[Tuple[str, int]] = []
    for cid in sorted(instance.courses.keys()):
        c = instance.courses[cid]
        for idx in range(c.hours_per_week):
            sessions.append((cid, idx))
    return sessions


def _valid_candidates(instance: TimetableInstance) -> Dict[str, List[Tuple[str, str]]]:
    cands: Dict[str, List[Tuple[str, str]]] = {}
    for cid, c in instance.courses.items():
        t = instance.teachers.get(c.teacher_id)
        g = instance.groups.get(c.group_id)
        t_avail = set(t.available_slots) if t else {s.slot_id for s in instance.timeslots}
        g_blocked = set(g.blocked_slots) if g else set()

        valid_rooms = [
            rid for rid, r in instance.rooms.items()
            if (not g or r.capacity >= g.student_count)
            and (not c.requires_lab or r.room_type == "laboratorio")
        ]
        if not valid_rooms:
            valid_rooms = list(instance.rooms.keys())

        pairs = []
        for s in instance.timeslots:
            if s.slot_id in t_avail and s.slot_id not in g_blocked:
                for rid in valid_rooms:
                    if s.slot_id in instance.rooms[rid].available_slots:
                        pairs.append((s.slot_id, rid))
        if not pairs:
            # Fallback to any slot/room
            pairs = [(s.slot_id, rid) for s in instance.timeslots for rid in valid_rooms]
        cands[cid] = pairs
    return cands


def _repair_chromosome(
    chrom: List[Tuple[str, str]],
    sessions: List[Tuple[str, int]],
    instance: TimetableInstance,
    cands: Dict[str, List[Tuple[str, str]]],
    rng: random.Random,
    slot_info: Dict[str, Tuple[str, int]] | None = None,
    max_inst_h: int = 8,
) -> List[Tuple[str, str]]:
    """Repair pass for H1-H3 overlaps, H8 (8h daily span), and H9 (6+h daily coverage)."""
    if slot_info is None:
        slot_info = _build_slot_info(instance)

    used_t: Dict[Tuple[str, str], int] = defaultdict(int)
    used_g: Dict[Tuple[str, str], int] = defaultdict(int)
    used_r: Dict[Tuple[str, str], int] = defaultdict(int)
    g_day_orders: Dict[Tuple[str, str], List[int]] = defaultdict(list)
    t_day_orders: Dict[Tuple[str, str], List[int]] = defaultdict(list)
    c_day_indices: Dict[Tuple[str, str], List[int]] = defaultdict(list)

    repaired = list(chrom)
    for i, (sid, rid) in enumerate(repaired):
        cid, _ = sessions[i]
        c = instance.courses[cid]
        used_t[(c.teacher_id, sid)] += 1
        used_g[(c.group_id, sid)] += 1
        used_r[(rid, sid)] += 1
        day, order = slot_info.get(sid, ("", 0))
        if day:
            g_day_orders[(c.group_id, day)].append(order)
            t_day_orders[(c.teacher_id, day)].append(order)
            c_day_indices[(cid, day)].append(i)

    def _move_session(i: int, n_sid: str, n_rid: str) -> None:
        cid, _ = sessions[i]
        c = instance.courses[cid]
        o_sid, o_rid = repaired[i]
        o_day, o_ord = slot_info.get(o_sid, ("", 0))
        n_day, n_ord = slot_info.get(n_sid, ("", 0))

        used_t[(c.teacher_id, o_sid)] -= 1
        used_g[(c.group_id, o_sid)] -= 1
        used_r[(o_rid, o_sid)] -= 1
        if o_day:
            if o_ord in g_day_orders[(c.group_id, o_day)]:
                g_day_orders[(c.group_id, o_day)].remove(o_ord)
            if o_ord in t_day_orders[(c.teacher_id, o_day)]:
                t_day_orders[(c.teacher_id, o_day)].remove(o_ord)
            if i in c_day_indices[(cid, o_day)]:
                c_day_indices[(cid, o_day)].remove(i)

        repaired[i] = (n_sid, n_rid)
        used_t[(c.teacher_id, n_sid)] += 1
        used_g[(c.group_id, n_sid)] += 1
        used_r[(n_rid, n_sid)] += 1
        if n_day:
            g_day_orders[(c.group_id, n_day)].append(n_ord)
            t_day_orders[(c.teacher_id, n_day)].append(n_ord)
            c_day_indices[(cid, n_day)].append(i)

    # Phase 1: H9 — Courses with >= 6h/week must have at least 1 session every day
    for cid, c in instance.courses.items():
        if c.hours_per_week < 6:
            continue
        missing_days = [d for d in DAYS if len(c_day_indices[(cid, d)]) == 0]
        if not missing_days:
            continue
        pool = cands[cid]
        for d_dst in missing_days:
            donor_days = [d for d in DAYS if len(c_day_indices[(cid, d)]) >= 2]
            if not donor_days:
                break
            donor_days.sort(key=lambda d: len(c_day_indices[(cid, d)]), reverse=True)
            idx = c_day_indices[(cid, donor_days[0])][-1]
            day_cands = [sr for sr in pool if slot_info.get(sr[0], ("", 0))[0] == d_dst]
            if not day_cands:
                continue
            rng.shuffle(day_cands)
            chosen = None
            fallback_no_overlap = None
            for n_sid, n_rid in day_cands[:40]:
                if used_t[(c.teacher_id, n_sid)] == 0 and used_g[(c.group_id, n_sid)] == 0 and used_r[(n_rid, n_sid)] == 0:
                    _, n_ord = slot_info[n_sid]
                    if _fits_h8(g_day_orders[(c.group_id, d_dst)], n_ord, max_inst_h) and _fits_h8(
                        t_day_orders[(c.teacher_id, d_dst)], n_ord, max_inst_h
                    ):
                        chosen = (n_sid, n_rid)
                        break
                    if fallback_no_overlap is None:
                        fallback_no_overlap = (n_sid, n_rid)
            if chosen is None:
                chosen = fallback_no_overlap or day_cands[0]
            _move_session(idx, chosen[0], chosen[1])

    # Phase 2: H1-H3 overlaps and H8 daily 8h span limit
    indices = list(range(len(sessions)))
    rng.shuffle(indices)

    for i in indices:
        cid, _ = sessions[i]
        c = instance.courses[cid]
        sid, rid = repaired[i]
        day, order = slot_info.get(sid, ("", 0))

        has_overlap = used_t[(c.teacher_id, sid)] > 1 or used_g[(c.group_id, sid)] > 1 or used_r[(rid, sid)] > 1
        g_orders = g_day_orders.get((c.group_id, day), [])
        t_orders = t_day_orders.get((c.teacher_id, day), [])
        has_h8 = (
            (len(g_orders) >= 2 and (max(g_orders) - min(g_orders) + 1) > max_inst_h)
            or (len(t_orders) >= 2 and (max(t_orders) - min(t_orders) + 1) > max_inst_h)
        )

        if has_overlap or has_h8:
            must_keep_day = c.hours_per_week >= 6 and day != "" and len(c_day_indices[(cid, day)]) <= 1
            pool = cands[cid]
            if must_keep_day:
                filtered = [sr for sr in pool if slot_info.get(sr[0], ("", 0))[0] == day]
                if filtered:
                    pool = filtered

            sample = pool if len(pool) <= 45 else rng.sample(pool, 45)

            # Temporarily exclude current order from day spans to test candidate accurately
            if day:
                if order in g_day_orders[(c.group_id, day)]:
                    g_day_orders[(c.group_id, day)].remove(order)
                if order in t_day_orders[(c.teacher_id, day)]:
                    t_day_orders[(c.teacher_id, day)].remove(order)

            best_cand = None
            for n_sid, n_rid in sample:
                if n_sid == sid and n_rid == rid:
                    continue
                if used_t[(c.teacher_id, n_sid)] == 0 and used_g[(c.group_id, n_sid)] == 0 and used_r[(n_rid, n_sid)] == 0:
                    n_day, n_ord = slot_info.get(n_sid, ("", 0))
                    if _fits_h8(g_day_orders.get((c.group_id, n_day), []), n_ord, max_inst_h) and _fits_h8(
                        t_day_orders.get((c.teacher_id, n_day), []), n_ord, max_inst_h
                    ):
                        best_cand = (n_sid, n_rid)
                        break

            # Restore temporarily removed order before applying move (or leaving as-is)
            if day:
                g_day_orders[(c.group_id, day)].append(order)
                t_day_orders[(c.teacher_id, day)].append(order)

            if best_cand is not None:
                _move_session(i, best_cand[0], best_cand[1])

    return repaired


def solve_with_ga(
    instance: TimetableInstance,
    scenario: str = "C",
    pop_size: int = 40,
    generations: int = 80,
    mutation_rate: float = 0.12,
    crossover_rate: float = 0.8,
    time_limit_sec: float = 15.0,
    seed: int = 42,
) -> ScheduleSolution:
    """Single run of the Genetic Algorithm."""
    t0 = time.time()
    rng = random.Random(seed)
    sessions = _build_session_list(instance)
    cands = _valid_candidates(instance)
    slot_info = _build_slot_info(instance)
    max_inst_h = SCENARIO_PRESETS.get(scenario, SCENARIO_PRESETS["C"]).max_institution_hours

    def decode(chrom: List[Tuple[str, str]]) -> ScheduleSolution:
        assigns = [
            Assignment(course_id=sessions[i][0], session_idx=sessions[i][1], slot_id=chrom[i][0], room_id=chrom[i][1])
            for i in range(len(sessions))
        ]
        return ScheduleSolution(
            instance_id=instance.instance_id,
            solver_name="Algoritmo Genético (R3)",
            scenario=scenario,
            assignments=assigns,
        )

    def fitness(chrom: List[Tuple[str, str]]) -> Tuple[float, Dict[str, Any]]:
        rep = validate_schedule(instance, decode(chrom), scenario=scenario)
        score = rep["total_hard_violations"] * 10000.0 + rep["soft_penalty"]
        return score, rep

    # Initialize population with repair
    population: List[List[Tuple[str, str]]] = []
    for _ in range(pop_size):
        chrom = [rng.choice(cands[cid]) for cid, _ in sessions]
        chrom = _repair_chromosome(chrom, sessions, instance, cands, rng, slot_info=slot_info, max_inst_h=max_inst_h)
        population.append(chrom)

    best_chrom = population[0]
    best_score = float("inf")
    best_rep: Dict[str, Any] = {}

    for gen in range(generations):
        if time.time() - t0 > time_limit_sec:
            break

        scored = []
        for chrom in population:
            sc, rep = fitness(chrom)
            scored.append((sc, chrom, rep))
            if sc < best_score:
                best_score = sc
                best_chrom = list(chrom)
                best_rep = rep

        scored.sort(key=lambda x: x[0])
        # Elitism (top 4)
        next_pop = [list(scored[i][1]) for i in range(min(4, len(scored)))]

        def tournament() -> List[Tuple[str, str]]:
            k = rng.sample(scored, min(3, len(scored)))
            k.sort(key=lambda x: x[0])
            return k[0][1]

        while len(next_pop) < pop_size:
            p1 = tournament()
            p2 = tournament()
            if rng.random() < crossover_rate and len(sessions) > 2:
                pt = rng.randint(1, len(sessions) - 1)
                c1 = p1[:pt] + p2[pt:]
                c2 = p2[:pt] + p1[pt:]
            else:
                c1, c2 = list(p1), list(p2)

            for child in (c1, c2):
                for i in range(len(child)):
                    if rng.random() < mutation_rate:
                        child[i] = rng.choice(cands[sessions[i][0]])
                child = _repair_chromosome(child, sessions, instance, cands, rng, slot_info=slot_info, max_inst_h=max_inst_h)
                next_pop.append(child)
                if len(next_pop) >= pop_size:
                    break

        population = next_pop

    elapsed = round(time.time() - t0, 3)
    sol = decode(best_chrom)
    sol.solve_time_sec = elapsed
    sol.status = "FEASIBLE" if best_rep.get("feasible") else "HEURISTIC_BEST"
    sol.validation_report = best_rep
    return sol


def run_ga_experiment(
    instance: TimetableInstance,
    scenario: str = "C",
    n_runs: int = 10,
    time_limit_per_run: float = 8.0,
) -> Tuple[ScheduleSolution, Dict[str, Any]]:
    """Execute 10 independent GA runs and compute statistical summary."""
    runs: List[ScheduleSolution] = []
    for r in range(n_runs):
        sol = solve_with_ga(
            instance,
            scenario=scenario,
            pop_size=36,
            generations=60,
            time_limit_sec=time_limit_per_run,
            seed=100 + r,
        )
        runs.append(sol)

    hard_vals = [s.validation_report["total_hard_violations"] for s in runs]
    soft_vals = [s.validation_report["soft_penalty"] for s in runs]
    times = [s.solve_time_sec for s in runs]
    feasible_cnt = sum(1 for s in runs if s.validation_report["feasible"])

    best_sol = min(
        runs,
        key=lambda s: (s.validation_report["total_hard_violations"], s.validation_report["soft_penalty"]),
    )

    def _mean(xs):
        return sum(xs) / len(xs)

    def _std(xs):
        m = _mean(xs)
        return math.sqrt(sum((x - m) ** 2 for x in xs) / len(xs))

    stats = {
        "n_runs": n_runs,
        "feasible_runs": feasible_cnt,
        "hard_mean": round(_mean(hard_vals), 2),
        "hard_std": round(_std(hard_vals), 2),
        "soft_mean": round(_mean(soft_vals), 2),
        "soft_std": round(_std(soft_vals), 2),
        "soft_min": round(min(soft_vals), 2),
        "soft_max": round(max(soft_vals), 2),
        "time_mean_sec": round(_mean(times), 3),
    }
    return best_sol, stats
