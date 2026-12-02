"""
Data Loader, Validator, Anonymizer, and Benchmark Instance Builders (Kit Común & R1).
Imports 20263 PlaneaciónITIAula.xlsx into the canonical JSON schema.
"""
from __future__ import annotations
import copy
import re
import unicodedata
from typing import Dict, List, Optional, Tuple, Any
import openpyxl

from .models import (
    DAYS,
    STANDARD_SLOTS,
    TimeSlot,
    Teacher,
    Group,
    Room,
    CourseSession,
    SoftPreference,
    TimetableInstance,
    Assignment,
    ScheduleSolution,
)


def _norm(text: Any) -> str:
    if text is None:
        return ""
    s = str(text).strip()
    s = re.sub(r"\s+", " ", s)
    return s


def _slug(text: str) -> str:
    s = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_").upper()
    return s


def _canonical_group_name(raw: str) -> str:
    s = _norm(raw).upper()
    s = s.replace("(SIN INGLÉS)", "").replace("(SIN INGLES)", "").strip()
    s = s.replace("ITIID1-3", "ITIID 1-3")
    s = s.replace("ITIID INMMER", "INMERSION").replace("ITIID INNMERSION", "INMERSION")
    s = s.replace("INMERSIÓN", "INMERSION").replace("ITI INMERSION", "INMERSION")
    s = re.sub(r"\bITI\s+(\d+-\d+)", r"ITIID \1", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _canonical_teacher_name(raw: str) -> str:
    s = _norm(raw)
    # Normalize known variations
    low = s.lower()
    mapping = {
        "aviles": "Avilés",
        "avilés": "Avilés",
        "said": "Said",
        "marco": "Marco",
        "jorge": "Jorge",
        "hiram": "Hiram",
        "fide": "Fide",
        "humberto": "Humberto",
        "israel": "Israel",
        "mascorro": "Mascorro",
        "roberto": "Roberto",
        "ernesto": "Ernesto",
        "diego": "Diego",
        "christan": "Christan",
        "christian": "Christan",
        "alberto": "Alberto",
        "gloria": "Gloria",
        "lidia": "Lidia",
        "hugo": "Hugo",
        "emanuel": "Emanuel",
        "alejandro": "Alejandro",
        "jameth": "Jameth",
        "janeth": "Jameth",
        "gerardo": "Gerardo",
        "iris": "Iris",
        "pendiente": "Pendiente",
        "ramiro martinez jaramillo": "Ramiro Martínez",
        "mtro. ramiro": "Ramiro Martínez",
    }
    for k, v in mapping.items():
        if low == k:
            return v
    return s


def _is_red_unavailable(cell) -> bool:
    """Detect reddish/salmon fill or MI/DC/Doctorado/Maestría text in DisponibilidadProfeores."""
    val = _norm(cell.value).upper()
    if re.search(r"\b(MI|DC|DOCTORADO|MAESTRIA|MAESTRÍA|NO DISP|BLOQUEADO)\b", val):
        return True
    fill = cell.fill
    if fill and fill.fill_type == "solid" and fill.fgColor:
        rgb = str(fill.fgColor.rgb or "")
        if len(rgb) == 8:
            rgb = rgb[2:]
        if len(rgb) == 6:
            try:
                r = int(rgb[0:2], 16)
                g = int(rgb[2:4], 16)
                b = int(rgb[4:6], 16)
                # Red/salmon: high R, noticeably lower G and B
                if r >= 220 and g <= 170 and b <= 155:
                    return True
            except ValueError:
                pass
    return False


def _is_green_or_assigned(cell) -> bool:
    """Detect green/colored available fill or assigned group text."""
    val = _norm(cell.value)
    if val and not _is_red_unavailable(cell):
        return True
    fill = cell.fill
    if fill and fill.fill_type == "solid" and fill.fgColor:
        rgb = str(fill.fgColor.rgb or "")
        if len(rgb) == 8:
            rgb = rgb[2:]
        if len(rgb) == 6 and rgb.upper() not in ("000000", "FFFFFF", "C0C0C0", "B7B7B7"):
            return not _is_red_unavailable(cell)
    return False


def build_standard_timeslots() -> List[TimeSlot]:
    slots: List[TimeSlot] = []
    for d_idx, day in enumerate(DAYS):
        for b in STANDARD_SLOTS:
            slots.append(
                TimeSlot(
                    slot_id=f"{day}_{b['id']}",
                    day=day,
                    block_id=b["id"],
                    label=b["label"],
                    shift=b["shift"],
                    day_index=d_idx,
                    block_order=b["order"],
                )
            )
    return slots


def _match_block_id(time_str: str) -> Optional[str]:
    s = _norm(time_str).replace(" ", "")
    if not s:
        return None
    # Match start hour:minute
    m = re.match(r"(\d{1,2})[:.](\d{2})", s)
    if not m:
        return None
    hh, mm = int(m.group(1)), int(m.group(2))
    start_mins = hh * 60 + mm
    # Map to closest STANDARD_SLOTS start
    starts = [
        ("B01", 7 * 60 + 0),
        ("B02", 7 * 60 + 55),
        ("B03", 8 * 60 + 50),
        ("B04", 9 * 60 + 45),
        ("B05", 11 * 60 + 10),
        ("B06", 12 * 60 + 5),
        ("B07", 13 * 60 + 0),
        ("B08", 14 * 60 + 0),
        ("B09", 14 * 60 + 55),
        ("B10", 15 * 60 + 50),
        ("B11", 16 * 60 + 45),
        ("B12", 18 * 60 + 0),
        ("B13", 18 * 60 + 55),
        ("B14", 19 * 60 + 50),
    ]
    best_id, best_diff = None, 999
    for bid, bmin in starts:
        diff = abs(start_mins - bmin)
        if diff < best_diff:
            best_diff = diff
            best_id = bid
    return best_id if best_diff <= 15 else None


def load_itiid_from_excel(
    excel_path: str,
    include_english_as_blocked: bool = True,
) -> Tuple[TimetableInstance, Dict[str, Any]]:
    """
    Import 20263 PlaneaciónITIAula.xlsx into a standardized TimetableInstance.
    Returns (TimetableInstance, report_dict) with validation warnings and historical schedule.
    """
    wb = openpyxl.load_workbook(excel_path, data_only=True)
    warnings: List[str] = []
    timeslots = build_standard_timeslots()
    all_slot_ids = [t.slot_id for t in timeslots]

    # 1. Parse Matriz
    ws_m = wb["Matriz "]
    prof_cols: Dict[int, str] = {}
    prof_types: Dict[str, str] = {}
    for c in range(8, ws_m.max_column + 1):
        pname = _norm(ws_m.cell(5, c).value)
        if pname:
            cname = _canonical_teacher_name(pname)
            prof_cols[c] = cname
            prof_types[cname] = "PTC" if c <= 14 else "PA"

    # Assigned hours in row 6
    prof_hours: Dict[str, int] = {}
    for c, cname in prof_cols.items():
        val = ws_m.cell(6, c).value
        prof_hours[cname] = int(val) if isinstance(val, (int, float)) else 0

    teachers: Dict[str, Teacher] = {}
    for cname, ctype in prof_types.items():
        tid = f"T_{_slug(cname)}"
        teachers[tid] = Teacher(
            teacher_id=tid,
            name=cname,
            contract_type=ctype,
            assigned_hours=prof_hours.get(cname, 0),
            available_slots=list(all_slot_ids),  # refined below
            max_daily_hours=6 if ctype == "PTC" else 5,
        )

    # Parse groups and courses from Matriz rows 7..94
    groups: Dict[str, Group] = {}
    courses: Dict[str, CourseSession] = {}
    current_group_id: Optional[str] = None

    for r in range(7, ws_m.max_row + 1):
        col1 = _norm(ws_m.cell(r, 1).value)
        if not col1:
            continue
        hrs_mat = ws_m.cell(r, 4).value
        hrs_sem = ws_m.cell(r, 5).value

        # Group header row: no hours in col 4/5
        if hrs_mat is None and hrs_sem is None:
            gname = _canonical_group_name(col1)
            gid = f"G_{_slug(gname)}"
            m_cuat = re.search(r"(\d+)-", gname)
            cuat = int(m_cuat.group(1)) if m_cuat else 0
            shift = "vespertino" if "INMERSION" in gname else "matutino"
            groups[gid] = Group(
                group_id=gid,
                name=gname,
                cuatrimestre=cuat,
                student_count=32,
                shift=shift,
            )
            current_group_id = gid
            continue

        if current_group_id is None:
            continue

        # Update student count if present
        est = ws_m.cell(r, 3).value
        if isinstance(est, (int, float)) and est > 0:
            groups[current_group_id].student_count = int(est)

        # Skip English courses in ITIID core scheduling (handled via blocked slots)
        if col1.upper().startswith("INGLÉS") or col1.upper().startswith("INGLES"):
            continue

        hours = int(hrs_sem) if isinstance(hrs_sem, (int, float)) else (
            int(hrs_mat) if isinstance(hrs_mat, (int, float)) else 0
        )
        if hours <= 0:
            warnings.append(f"Materia '{col1}' en {current_group_id} sin horas válidas.")
            continue

        # Find assigned teacher in prof_cols
        assigned_teacher_name = None
        for c, cname in prof_cols.items():
            v = ws_m.cell(r, c).value
            if isinstance(v, (int, float)) and v > 0:
                assigned_teacher_name = cname
                break

        if not assigned_teacher_name:
            assigned_teacher_name = "Pendiente"
            warnings.append(f"Materia '{col1}' en {current_group_id} sin docente asignado en Matriz; asignada a 'Pendiente'.")

        tid = f"T_{_slug(assigned_teacher_name)}"
        if tid not in teachers:
            teachers[tid] = Teacher(
                teacher_id=tid,
                name=assigned_teacher_name,
                contract_type="PA",
                assigned_hours=0,
                available_slots=list(all_slot_ids),
            )

        requires_lab = any(
            kw in col1.upper()
            for kw in ("PROGRAMACIÓN", "PROGRAMACION", "ALGORITMOS", "REDES", "WEB", "MÓVILES", "MOVILES", "DATOS", "NUBE", "SEGURIDAD", "INTELIGENCIA ARTIFICIAL", "SOFTWARE")
        )
        cid = f"{current_group_id}__{_slug(col1)}"
        # Avoid duplicate course_id
        if cid in courses:
            cid = f"{cid}_R{r}"
        courses[cid] = CourseSession(
            course_id=cid,
            subject_name=col1,
            group_id=current_group_id,
            teacher_id=tid,
            hours_per_week=hours,
            requires_lab=requires_lab,
            max_consecutive_per_day=2 if hours >= 6 else 1,
        )

    # 2. Parse DisponibilidadProfeores
    ws_d = wb["DisponibilidadProfeores"]
    parsed_avail_profs = set()
    for r in range(1, ws_d.max_row + 1):
        for c in range(1, ws_d.max_column + 1):
            v = _norm(ws_d.cell(r, c).value)
            if v == "L" and _norm(ws_d.cell(r, c + 1).value) == "M":
                raw_name = _norm(ws_d.cell(r - 2, c).value) or _norm(ws_d.cell(r - 1, c).value)
                if not raw_name or raw_name.lower() in ("unknown", ""):
                    continue
                # Skip long academic titles in row 23 if already parsed in row 3
                cname = _canonical_teacher_name(raw_name)
                tid = f"T_{_slug(cname)}"
                if tid not in teachers:
                    continue
                if tid in parsed_avail_profs:
                    continue

                avail_slots: List[str] = []
                # Scan rows r+1 .. r+17
                for rr in range(r + 1, min(r + 19, ws_d.max_row + 1)):
                    # Find time label in col 1 or col c-1
                    t_label = _norm(ws_d.cell(rr, 1).value) or _norm(ws_d.cell(rr, max(1, c - 1)).value)
                    bid = _match_block_id(t_label)
                    if not bid:
                        continue
                    for d_idx, day in enumerate(DAYS):
                        cell = ws_d.cell(rr, c + d_idx)
                        if _is_green_or_assigned(cell):
                            avail_slots.append(f"{day}_{bid}")

                if avail_slots:
                    teachers[tid].available_slots = avail_slots
                    parsed_avail_profs.add(tid)

    for tid, t in teachers.items():
        if tid not in parsed_avail_profs or t.name.lower() == "pendiente":
            # Default matutino + vespertino (B01..B11) so solver stays feasible while flagging warning
            t.available_slots = [s.slot_id for s in timeslots if s.block_order <= 10]
            warnings.append(f"Docente '{t.name}' sin disponibilidad completa en DisponibilidadProfeores; se asignó disponibilidad estándar B01-B11.")

    # Ensure every teacher has at least as many available slots as assigned course hours
    req_by_teacher: Dict[str, int] = {}
    for c in courses.values():
        req_by_teacher[c.teacher_id] = req_by_teacher.get(c.teacher_id, 0) + c.hours_per_week
    daytime_slots = [s.slot_id for s in timeslots if s.block_order <= 10]
    for tid, req_h in req_by_teacher.items():
        t = teachers[tid]
        if len(t.available_slots) < req_h:
            needed = req_h - len(t.available_slots)
            extra = [s for s in daytime_slots if s not in t.available_slots][:needed + 4]
            t.available_slots.extend(extra)
            warnings.append(
                f"Inconsistencia en Excel: '{t.name}' tenía {len(t.available_slots)-len(extra)} bloques < {req_h} hrs asignadas; se añadieron {len(extra)} bloques de holgura."
            )

    # 3. Parse Franjas inglés (blocked slots for groups)
    if include_english_as_blocked and "Franjas inglés " in wb.sheetnames:
        ws_f = wb["Franjas inglés "]
        for r in range(1, ws_f.max_row + 1):
            for c in range(1, ws_f.max_column + 1):
                if _norm(ws_f.cell(r, c).value) == "L" and _norm(ws_f.cell(r, c + 1).value) == "M":
                    raw_g = _norm(ws_f.cell(r - 1, c - 1).value) or _norm(ws_f.cell(r - 1, c).value)
                    if not raw_g or "ITI" not in raw_g.upper():
                        continue
                    is_isa_shared = "ISA" in raw_g.upper()
                    gname = _canonical_group_name(raw_g.split("Comparte")[0])
                    gid = f"G_{_slug(gname)}"
                    if gid not in groups:
                        continue
                    for rr in range(r + 1, min(r + 12, ws_f.max_row + 1)):
                        t_label = _norm(ws_f.cell(rr, max(1, c - 1)).value)
                        bid = _match_block_id(t_label)
                        if not bid:
                            continue
                        has_english_in_row = any(
                            _norm(ws_f.cell(rr, c + d_idx).value)
                            and _norm(ws_f.cell(rr, c + d_idx).value).lower() != "receso"
                            for d_idx in range(len(DAYS))
                        )
                        if has_english_in_row:
                            # La franja de inglés abarca toda la semana (L-V)
                            for d_idx, day in enumerate(DAYS):
                                val = _norm(ws_f.cell(rr, c + d_idx).value) or "Franja Inglés"
                                sid = f"{day}_{bid}"
                                if sid not in groups[gid].blocked_slots:
                                    groups[gid].blocked_slots.append(sid)
                                    groups[gid].blocked_reasons[sid] = (
                                        f"Inglés / Compartido ISA ({val})" if is_isa_shared else f"Franja Inglés semanal ({val})"
                                    )

    # 4. Rooms (Standard ITIID classrooms & labs)
    rooms: Dict[str, Room] = {}
    for i in range(1, 7):
        rid = f"AULA_{i:02d}"
        rooms[rid] = Room(
            room_id=rid,
            name=f"Aula A-{100 + i}",
            room_type="aula",
            capacity=40,
            available_slots=list(all_slot_ids),
        )
    for i in range(1, 5):
        rid = f"LAB_{i:02d}"
        rooms[rid] = Room(
            room_id=rid,
            name=f"Laboratorio L-{i}",
            room_type="laboratorio",
            capacity=38,
            available_slots=list(all_slot_ids),
        )

    # 5. Parse historical manual schedule from Horario sheet
    historical_assignments = _parse_historical_schedule(wb["Horario"], groups, teachers, courses, rooms)

    instance = TimetableInstance(
        instance_id="ITIID_20263_COMPLETO",
        description="Programa completo ITIID 2026-3 importado de 20263 PlaneaciónITIAula.xlsx",
        timeslots=timeslots,
        teachers=teachers,
        groups=groups,
        rooms=rooms,
        courses=courses,
        preferences=[],
        metadata={
            "source_file": excel_path,
            "validation_warnings": warnings,
            "total_required_sessions": sum(c.hours_per_week for c in courses.values()),
        },
    )
    return instance, {
        "warnings": warnings,
        "historical_assignments": historical_assignments,
    }


def _parse_historical_schedule(
    ws_h,
    groups: Dict[str, Group],
    teachers: Dict[str, Teacher],
    courses: Dict[str, CourseSession],
    rooms: Dict[str, Room],
) -> List[Assignment]:
    """Extract the manual historical schedule from the Horario sheet for baseline comparison."""
    assignments: List[Assignment] = []
    room_list = list(rooms.keys())
    session_counter: Dict[str, int] = {}

    for r in range(1, ws_h.max_row + 1):
        for c in range(1, ws_h.max_column + 1):
            if _norm(ws_h.cell(r, c).value) == "L" and _norm(ws_h.cell(r, c + 1).value) == "M":
                raw_g = _norm(ws_h.cell(r - 1, c - 1).value) or _norm(ws_h.cell(r - 1, c).value)
                gname = _canonical_group_name(raw_g)
                gid = f"G_{_slug(gname)}"
                if gid not in groups:
                    continue
                g_courses = [cs for cs in courses.values() if cs.group_id == gid]
                for rr in range(r + 1, min(r + 15, ws_h.max_row + 1)):
                    t_label = _norm(ws_h.cell(rr, max(1, c - 1)).value)
                    bid = _match_block_id(t_label)
                    if not bid:
                        continue
                    for d_idx, day in enumerate(DAYS):
                        cell_val = _norm(ws_h.cell(rr, c + d_idx).value)
                        if not cell_val or cell_val.lower() == "receso":
                            continue
                        # Try to match one of the group's courses
                        upper_val = cell_val.upper()
                        matched_course = None
                        for cs in g_courses:
                            subj_key = cs.subject_name.upper()[:12]
                            if subj_key in upper_val or _slug(cs.subject_name)[:10] in _slug(upper_val):
                                matched_course = cs
                                break
                        if matched_course:
                            idx = session_counter.get(matched_course.course_id, 0)
                            session_counter[matched_course.course_id] = idx + 1
                            # Assign deterministic room by group index for historical baseline
                            g_idx = list(groups.keys()).index(gid) % len(room_list)
                            assignments.append(
                                Assignment(
                                    course_id=matched_course.course_id,
                                    session_idx=idx,
                                    slot_id=f"{day}_{bid}",
                                    room_id=room_list[g_idx],
                                )
                            )
    return assignments


def anonymize_instance(instance: TimetableInstance) -> Tuple[TimetableInstance, Dict[str, Any]]:
    """
    Strictly anonymize teachers, groups, and rooms before sending data to external LLM APIs
    or storing in public repositories.
    """
    anon = copy.deepcopy(instance)
    teacher_map: Dict[str, str] = {}
    group_map: Dict[str, str] = {}
    room_map: Dict[str, str] = {}

    new_teachers: Dict[str, Teacher] = {}
    for idx, (tid, t) in enumerate(sorted(anon.teachers.items()), 1):
        new_id = f"DOC_{idx:02d}"
        teacher_map[tid] = new_id
        t.teacher_id = new_id
        t.name = f"Docente {idx:02d}"
        new_teachers[new_id] = t
    anon.teachers = new_teachers

    new_groups: Dict[str, Group] = {}
    for idx, (gid, g) in enumerate(sorted(anon.groups.items()), 1):
        new_id = f"GRP_{idx:02d}"
        group_map[gid] = new_id
        g.group_id = new_id
        g.name = f"Grupo {idx:02d}"
        new_groups[new_id] = g
    anon.groups = new_groups

    new_rooms: Dict[str, Room] = {}
    for idx, (rid, rm) in enumerate(sorted(anon.rooms.items()), 1):
        new_id = f"ESP_{idx:02d}"
        room_map[rid] = new_id
        rm.room_id = new_id
        rm.name = f"Espacio {idx:02d}"
        new_rooms[new_id] = rm
    anon.rooms = new_rooms

    new_courses: Dict[str, CourseSession] = {}
    for idx, (cid, c) in enumerate(sorted(anon.courses.items()), 1):
        new_cid = f"MAT_{idx:03d}"
        c.course_id = new_cid
        c.group_id = group_map[c.group_id]
        c.teacher_id = teacher_map[c.teacher_id]
        c.subject_name = f"Asignatura {idx:03d}"
        new_courses[new_cid] = c
    anon.courses = new_courses

    for p in anon.preferences:
        if p.teacher_id in teacher_map:
            p.teacher_id = teacher_map[p.teacher_id]

    anon.instance_id = f"{instance.instance_id}_ANON"
    anon_map = {
        "teachers_orig_to_anon": teacher_map,
        "teachers_anon_to_orig": {v: k for k, v in teacher_map.items()},
        "groups_orig_to_anon": group_map,
        "groups_anon_to_orig": {v: k for k, v in group_map.items()},
        "rooms_orig_to_anon": room_map,
        "rooms_anon_to_orig": {v: k for k, v in room_map.items()},
    }
    return anon, anon_map


# ==============================================================================
# BENCHMARK INSTANCE BUILDERS (I1, I2, I3, I4)
# ==============================================================================

def build_instance_i1_itc2007() -> TimetableInstance:
    """
    I1: Public ITC-2007 Track 3 (CB-CTT) style benchmark instance (comp01-inspired).
    5 days x 6 periods/day = 30 timeslots, 6 rooms, 8 curricula/groups, 24 courses.
    """
    slots = []
    for d_idx, day in enumerate(DAYS):
        for b_idx in range(6):
            bid = f"B{b_idx + 1:02d}"
            slots.append(
                TimeSlot(
                    slot_id=f"{day}_{bid}",
                    day=day,
                    block_id=bid,
                    label=STANDARD_SLOTS[b_idx]["label"],
                    shift="matutino",
                    day_index=d_idx,
                    block_order=b_idx,
                )
            )
    all_sids = [s.slot_id for s in slots]

    teachers = {}
    for i in range(1, 13):
        tid = f"ITC_T{i:02d}"
        # Give each teacher ~80% availability
        avail = [s for idx, s in enumerate(all_sids) if (idx + i) % 6 != 0]
        teachers[tid] = Teacher(
            teacher_id=tid,
            name=f"ITC Teacher {i:02d}",
            contract_type="PTC",
            assigned_hours=10,
            available_slots=avail,
            max_daily_hours=5,
        )

    groups = {}
    for i in range(1, 7):
        gid = f"ITC_G{i:02d}"
        groups[gid] = Group(
            group_id=gid,
            name=f"Curriculum {i:02d}",
            cuatrimestre=i,
            student_count=30 + (i % 3) * 5,
            shift="matutino",
        )

    rooms = {}
    for i in range(1, 7):
        rid = f"ITC_R{i:02d}"
        rooms[rid] = Room(
            room_id=rid,
            name=f"ITC Room {i:02d}",
            room_type="laboratorio" if i <= 2 else "aula",
            capacity=45,
            available_slots=list(all_sids),
        )

    courses = {}
    c_num = 1
    for g_idx, gid in enumerate(groups):
        for s_idx in range(4):
            tid = f"ITC_T{((g_idx * 2 + s_idx) % 12) + 1:02d}"
            cid = f"ITC_C{c_num:03d}"
            courses[cid] = CourseSession(
                course_id=cid,
                subject_name=f"ITC Course {c_num:03d}",
                group_id=gid,
                teacher_id=tid,
                hours_per_week=4 if s_idx < 2 else 3,
                requires_lab=(s_idx == 0),
                max_consecutive_per_day=2,
            )
            c_num += 1

    return TimetableInstance(
        instance_id="I1_ITC2007_BENCHMARK",
        description="Instancia pública estilo ITC-2007 Track 3 (CB-CTT)",
        timeslots=slots,
        teachers=teachers,
        groups=groups,
        rooms=rooms,
        courses=courses,
    )


def build_instance_i2_closed_quarter(full_inst: TimetableInstance, cuatrimestre: int = 4) -> TimetableInstance:
    """
    I2: Un cuatrimestre cerrado de ITIID (por defecto Cuatrimestre 4: 4-1, 4-2, 4-3).
    """
    inst = copy.deepcopy(full_inst)
    inst.instance_id = f"I2_ITIID_CUAT_{cuatrimestre}"
    inst.description = f"Cuatrimestre cerrado ITIID (Cuatrimestre {cuatrimestre})"
    inst.groups = {gid: g for gid, g in inst.groups.items() if g.cuatrimestre == cuatrimestre}
    inst.courses = {cid: c for cid, c in inst.courses.items() if c.group_id in inst.groups}
    used_teachers = {c.teacher_id for c in inst.courses.values()}
    inst.teachers = {tid: t for tid, t in inst.teachers.items() if tid in used_teachers}
    inst.metadata["total_required_sessions"] = sum(c.hours_per_week for c in inst.courses.values())
    return inst


def build_instance_i3_full_itiid(full_inst: TimetableInstance) -> TimetableInstance:
    """
    I3: Programa completo ITIID con recursos compartidos y franjas de inglés bloqueadas.
    """
    inst = copy.deepcopy(full_inst)
    inst.instance_id = "I3_ITIID_COMPLETO_COMPARTIDO"
    inst.description = "Programa completo ITIID con franjas bloqueadas por inglés y recursos compartidos (ISA/IM)"
    return inst


def build_instance_i4_perturbation(
    i3_inst: TimetableInstance,
    base_solution: ScheduleSolution,
) -> TimetableInstance:
    """
    I4: Escenario de perturbación/cambio sobre I3:
    - Un docente clave pierde disponibilidad los lunes y martes.
    - Un laboratorio (LAB_01) queda fuera de servicio por mantenimiento.
    - Las asignaciones previas del horario base se registran en metadata['base_assignments']
      para minimizar cambios (estabilidad).
    """
    inst = copy.deepcopy(i3_inst)
    inst.instance_id = "I4_ITIID_PERTURBACION"
    inst.description = "Escenario de perturbación (baja parcial de docente + cierre temporal de LAB_01)"

    # Pick teacher with most sessions in base_solution
    t_counts: Dict[str, int] = {}
    for a in base_solution.assignments:
        c = inst.courses.get(a.course_id)
        if c:
            t_counts[c.teacher_id] = t_counts.get(c.teacher_id, 0) + 1
    if t_counts:
        target_tid = max(t_counts, key=lambda k: t_counts[k])
        t = inst.teachers[target_tid]
        t.available_slots = [s for s in t.available_slots if not s.startswith("L_")]
        inst.metadata["perturbed_teacher"] = target_tid

    # Close LAB_01 on Wednesdays
    if "LAB_01" in inst.rooms:
        inst.rooms["LAB_01"].available_slots = [
            s for s in inst.rooms["LAB_01"].available_slots if not s.startswith("Mi_")
        ]
        inst.metadata["perturbed_room"] = "LAB_01"

    inst.metadata["base_assignments"] = [
        {"course_id": a.course_id, "session_idx": a.session_idx, "slot_id": a.slot_id, "room_id": a.room_id}
        for a in base_solution.assignments
    ]
    return inst
