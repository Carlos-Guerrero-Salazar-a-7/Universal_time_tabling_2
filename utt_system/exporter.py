"""
Export Module (Kit Común & R1): Generates Excel (.xlsx) and PDF (.pdf) reports
with the 4 mandatory views:
1. Sábana general de ITIID
2. Horario por docente
3. Horario por grupo
4. Horario por aula
"""
from __future__ import annotations
from collections import defaultdict
from typing import Dict, List, Tuple
import openpyxl
from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
from openpyxl.utils import get_column_letter

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter, landscape
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak
from reportlab.lib.styles import getSampleStyleSheet

from .models import DAYS, DAY_NAMES, STANDARD_SLOTS, TimetableInstance, ScheduleSolution


THIN_BORDER = Border(
    left=Side(style="thin", color="CCCCCC"),
    right=Side(style="thin", color="CCCCCC"),
    top=Side(style="thin", color="CCCCCC"),
    bottom=Side(style="thin", color="CCCCCC"),
)
HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
HEADER_FONT = Font(color="FFFFFF", bold=True, size=10)
SUBHEADER_FILL = PatternFill("solid", fgColor="D9E1F2")
SUBHEADER_FONT = Font(color="1F4E78", bold=True, size=9)
BLOCKED_FILL = PatternFill("solid", fgColor="FCE4D6")
ASSIGNED_FILL = PatternFill("solid", fgColor="E2EFDA")

# Colores para disponibilidad de docentes:
# Verde  → slot asignado Y dentro de la disponibilidad del docente
# Rojo   → slot asignado pero FUERA de la disponibilidad del docente (violación H4)
# Naranja suave → slot disponible pero sin asignación (libre)
# Gris claro → slot no disponible (bloqueado para el docente) y sin asignación
TEACHER_ASSIGNED_AVAIL_FILL = PatternFill("solid", fgColor="70AD47")   # Verde
TEACHER_ASSIGNED_UNAVAIL_FILL = PatternFill("solid", fgColor="FF0000")  # Rojo
TEACHER_FREE_AVAIL_FILL = PatternFill("solid", fgColor="D9F0D9")        # Verde muy claro
TEACHER_FREE_UNAVAIL_FILL = PatternFill("solid", fgColor="EDEDED")      # Gris muy claro
TEACHER_ASSIGNED_AVAIL_FONT = Font(color="FFFFFF", bold=True, size=9)
TEACHER_ASSIGNED_UNAVAIL_FONT = Font(color="FFFFFF", bold=True, size=9)


def _build_lookup(instance: TimetableInstance, solution: ScheduleSolution):
    by_group_slot: Dict[Tuple[str, str], List[str]] = defaultdict(list)
    by_teacher_slot: Dict[Tuple[str, str], List[str]] = defaultdict(list)
    by_room_slot: Dict[Tuple[str, str], List[str]] = defaultdict(list)

    for a in solution.assignments:
        c = instance.courses.get(a.course_id)
        if not c:
            continue
        t = instance.teachers.get(c.teacher_id)
        g = instance.groups.get(c.group_id)
        r = instance.rooms.get(a.room_id)
        t_name = t.name if t else c.teacher_id
        g_name = g.name if g else c.group_id
        r_name = r.name if r else a.room_id

        by_group_slot[(c.group_id, a.slot_id)].append(f"{c.subject_name}\n{t_name} | {r_name}")
        by_teacher_slot[(c.teacher_id, a.slot_id)].append(f"{c.subject_name}\n{g_name} | {r_name}")
        by_room_slot[(a.room_id, a.slot_id)].append(f"{c.subject_name}\n{g_name} | {t_name}")

    return by_group_slot, by_teacher_slot, by_room_slot


# Colores y estilos exactos de la hoja "Matriz " del archivo original
MATRIZ_PTC_FILL = PatternFill("solid", fgColor="C3E2FE")
MATRIZ_PA_FILL = PatternFill("solid", fgColor="DCE7DB")
MATRIZ_NUM_FILL = PatternFill("solid", fgColor="CCCCCC")
MATRIZ_SUBHDR_FILL = PatternFill("solid", fgColor="F3F3F4")
MATRIZ_HORAS_LBL_FILL = PatternFill("solid", fgColor="CCCCFF")
MATRIZ_SUM_YELLOW_FILL = PatternFill("solid", fgColor="FFFF00")
MATRIZ_SUM_GREEN_FILL = PatternFill("solid", fgColor="00FF00")
MATRIZ_GROUP_FILL = PatternFill("solid", fgColor="602E88")
MATRIZ_GROUP_FONT = Font(name="Arial", size=10, bold=True, color="FFFFFF")
MATRIZ_TITLE_FONT = Font(name="Arial", size=10, bold=True, color="000000")
MATRIZ_RED_FONT = Font(name="Arial", size=10, bold=False, color="FF0000")
MATRIZ_TEACHER_FONT = Font(name="Arial", size=10, bold=False, color="071924")
MATRIZ_BODY_FONT = Font(name="Arial", size=10, bold=False, color="000000")
MATRIZ_NUM_FONT = Font(name="Georgia", size=10, bold=False, color="000000")
MATRIZ_THIN_BORDER = Border(
    left=Side(style="thin", color="D9D9D9"),
    right=Side(style="thin", color="D9D9D9"),
    top=Side(style="thin", color="D9D9D9"),
    bottom=Side(style="thin", color="D9D9D9"),
)

# Colores y estilos exactos de la hoja "Franjas inglés " del archivo original
FRANJA_BANNER_FILL = PatternFill("solid", fgColor="8AABF6")
FRANJA_ITI_FILL = PatternFill("solid", fgColor="3E83CC")
FRANJA_GROUP_FILL = PatternFill("solid", fgColor="9275EB")
FRANJA_SIN_INGLES_FILL = PatternFill("solid", fgColor="E88593")
FRANJA_DAY_FILL = PatternFill("solid", fgColor="90CCFF")
FRANJA_TIME_FILL = PatternFill("solid", fgColor="CCFFFF")
FRANJA_RECESO_FILL = PatternFill("solid", fgColor="DFD9D8")
FRANJA_TEACHER_FILL = PatternFill("solid", fgColor="B5D3FB")
FRANJA_BOX_BORDER = Border(
    left=Side(style="thin", color="000000"),
    right=Side(style="thin", color="000000"),
    top=Side(style="thin", color="000000"),
    bottom=Side(style="thin", color="000000"),
)


def _write_matriz_sheet(
    ws: openpyxl.worksheet.worksheet.Worksheet,
    instance: TimetableInstance,
    solution: ScheduleSolution,
) -> None:
    """Populate Sabana_General with the exact structure and colors of the original 'Matriz ' sheet."""
    by_course = defaultdict(list)
    for a in solution.assignments:
        by_course[a.course_id].append(a)

    # Ordenar docentes: primero PTC, luego PA (preservando orden de aparición)
    ptc_teachers = [t for t in instance.teachers.values() if t.contract_type == "PTC"]
    pa_teachers = [t for t in instance.teachers.values() if t.contract_type != "PTC"]
    ordered_teachers = ptc_teachers + pa_teachers

    start_teacher_col = 8  # Columna H
    last_teacher_col = start_teacher_col + max(len(ordered_teachers) - 1, 0)

    # Fila 2: Título general
    if last_teacher_col >= 1:
        ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=max(last_teacher_col, 7))
    t_cell = ws.cell(2, 1, f"SÁBANA GENERAL Y ASIGNACIÓN DE DOCENTES — {instance.instance_id} ({solution.solver_name})")
    t_cell.font = Font(name="Arial", size=11, bold=True, color="1F4E78")

    # Fila 3: Encabezados de tipo de contrato (PTC vs PA)
    if ptc_teachers:
        ptc_end = start_teacher_col + len(ptc_teachers) - 1
        if ptc_end > start_teacher_col:
            ws.merge_cells(start_row=3, start_column=start_teacher_col, end_row=3, end_column=ptc_end)
        for c_i in range(start_teacher_col, ptc_end + 1):
            cell = ws.cell(3, c_i)
            cell.fill = MATRIZ_PTC_FILL
        c_ptc = ws.cell(3, start_teacher_col, "Profesores de tiempo completo")
        c_ptc.font = MATRIZ_TITLE_FONT
        c_ptc.alignment = Alignment(horizontal="center", vertical="bottom", wrap_text=True)

    if pa_teachers:
        pa_start = start_teacher_col + len(ptc_teachers)
        pa_end = pa_start + len(pa_teachers) - 1
        if pa_end > pa_start:
            ws.merge_cells(start_row=3, start_column=pa_start, end_row=3, end_column=pa_end)
        for c_i in range(pa_start, pa_end + 1):
            cell = ws.cell(3, c_i)
            cell.fill = MATRIZ_PA_FILL
        c_pa = ws.cell(3, pa_start, "Profesores de asignatura")
        c_pa.font = MATRIZ_TITLE_FONT
        c_pa.alignment = Alignment(horizontal="center", vertical="bottom")

    # Fila 4: Numeración de docentes
    for idx, _ in enumerate(ordered_teachers, 1):
        c_i = start_teacher_col + idx - 1
        cell = ws.cell(4, c_i, idx)
        cell.fill = MATRIZ_NUM_FILL
        cell.font = MATRIZ_BODY_FONT
        cell.alignment = Alignment(horizontal="center", vertical="bottom")

    # Fila 5: Encabezados rotados 90° (B5..G5 y nombres de docentes H5..)
    left_headers = [
        (2, "Grupos", MATRIZ_RED_FONT),
        (3, "Alumnos estimados", MATRIZ_RED_FONT),
        (4, "Horas x materia", MATRIZ_RED_FONT),
        (5, "Horas x Semana\n", MATRIZ_BODY_FONT),
        (6, "Resta", MATRIZ_BODY_FONT),
        (7, "¿horario?", MATRIZ_BODY_FONT),
    ]
    for col_i, label, fnt in left_headers:
        cell = ws.cell(5, col_i, label)
        cell.fill = MATRIZ_SUBHDR_FILL
        cell.font = fnt
        cell.alignment = Alignment(horizontal="right", vertical="bottom", textRotation=90, wrap_text=True)

    teacher_col_map: Dict[str, int] = {}
    for idx, t in enumerate(ordered_teachers):
        c_i = start_teacher_col + idx
        teacher_col_map[t.teacher_id] = c_i
        cell = ws.cell(5, c_i, t.name)
        cell.font = MATRIZ_TEACHER_FONT
        cell.alignment = Alignment(horizontal="right", vertical="bottom", textRotation=90, wrap_text=True)

    ws.row_dimensions[5].height = 175.5

    # Fila 6: Horas Asignadas (se llenan las fórmulas SUM después de escribir el cuerpo)
    ws.cell(6, 1, "Horas Asignadas").font = MATRIZ_BODY_FONT
    for c_i in range(1, 8):
        ws.cell(6, c_i).fill = MATRIZ_HORAS_LBL_FILL

    # Agrupar materias por grupo en orden de cuatrimestre y nombre
    courses_by_group = defaultdict(list)
    for c in instance.courses.values():
        courses_by_group[c.group_id].append(c)

    ordered_groups = sorted(
        instance.groups.values(),
        key=lambda g: (g.cuatrimestre, g.name),
    )

    cur_row = 7
    first_body_row = 8
    for g in ordered_groups:
        g_courses = courses_by_group.get(g.group_id, [])
        if not g_courses:
            continue

        # Fila morada de encabezado de grupo (#602E88, texto blanco en negrita)
        g_label = g.name
        if "1-1" in g.name or "4-1" in g.name:
            if any("INGL" in c.subject_name.upper() for c in g_courses) is False:
                g_label = f"{g.name} (Sin Inglés)"
        ws.cell(cur_row, 1, g_label).font = MATRIZ_GROUP_FONT
        for c_i in range(1, max(last_teacher_col, 7) + 1):
            ws.cell(cur_row, c_i).fill = MATRIZ_GROUP_FILL
        ws.row_dimensions[cur_row].height = 15.75
        cur_row += 1

        for c in g_courses:
            ws.cell(cur_row, 1, c.subject_name).font = MATRIZ_BODY_FONT
            c_stu = ws.cell(cur_row, 3, g.student_count)
            c_stu.font = MATRIZ_NUM_FONT
            c_stu.alignment = Alignment(horizontal="right", vertical="bottom")

            c_hm = ws.cell(cur_row, 4, c.hours_per_week)
            c_hm.font = MATRIZ_NUM_FONT
            c_hm.alignment = Alignment(horizontal="right", vertical="bottom")

            c_hs = ws.cell(cur_row, 5, c.hours_per_week)
            c_hs.font = MATRIZ_NUM_FONT
            c_hs.alignment = Alignment(horizontal="right", vertical="bottom")

            if last_teacher_col >= start_teacher_col:
                start_l = get_column_letter(start_teacher_col)
                end_l = get_column_letter(last_teacher_col)
                c_res = ws.cell(cur_row, 6, f"=E{cur_row}-SUM({start_l}{cur_row}:{end_l}{cur_row})")
            else:
                c_res = ws.cell(cur_row, 6, 0)
            c_res.font = MATRIZ_NUM_FONT
            c_res.alignment = Alignment(horizontal="right", vertical="bottom")

            alist = by_course.get(c.course_id, [])
            status_txt = f"{len(alist)}/{c.hours_per_week}"
            c_hor = ws.cell(cur_row, 7, status_txt)
            c_hor.font = MATRIZ_BODY_FONT
            c_hor.alignment = Alignment(horizontal="center", vertical="bottom")

            t_col = teacher_col_map.get(c.teacher_id)
            if t_col is not None:
                c_t = ws.cell(cur_row, t_col, c.hours_per_week)
                c_t.font = MATRIZ_BODY_FONT
                c_t.alignment = Alignment(horizontal="right", vertical="bottom")

            for c_i in range(1, max(last_teacher_col, 7) + 1):
                ws.cell(cur_row, c_i).border = MATRIZ_THIN_BORDER

            ws.row_dimensions[cur_row].height = 15.75
            cur_row += 1

    last_body_row = max(cur_row - 1, first_body_row)

    # Completar fórmulas SUM en Fila 6 con colores amarillo (PTC) / verde (PA)
    for idx, t in enumerate(ordered_teachers):
        c_i = start_teacher_col + idx
        col_l = get_column_letter(c_i)
        cell = ws.cell(6, c_i, f"=SUM({col_l}{first_body_row}:{col_l}{last_body_row})")
        cell.font = MATRIZ_BODY_FONT
        cell.alignment = Alignment(horizontal="center", vertical="bottom")
        cell.fill = MATRIZ_SUM_YELLOW_FILL if t.contract_type == "PTC" else MATRIZ_SUM_GREEN_FILL

    # Anchos de columna fieles a Matriz
    ws.column_dimensions["A"].width = 55.25
    ws.column_dimensions["B"].width = 4.0
    ws.column_dimensions["C"].width = 3.5
    ws.column_dimensions["D"].width = 3.5
    ws.column_dimensions["E"].width = 7.53
    ws.column_dimensions["F"].width = 4.5
    ws.column_dimensions["G"].width = 8.0
    for c_i in range(start_teacher_col, last_teacher_col + 1):
        ws.column_dimensions[get_column_letter(c_i)].width = 3.5


def _write_franjas_ingles_sheet(ws: openpyxl.worksheet.worksheet.Worksheet) -> None:
    """Transcribe the 'Franjas inglés ' sheet with the exact original layout and colors."""
    ws.merge_cells("A1:AX1")
    c_title = ws.cell(1, 1, "FRANJAS DE INGLÉS SEP DIC 2026")
    c_title.font = Font(name="Georgia", size=10, bold=False, color="000000")

    ws.merge_cells("A2:BK2")
    for c_i in range(1, 64):
        ws.cell(2, c_i).fill = FRANJA_BANNER_FILL

    ws.merge_cells("A4:A26")
    for r_i in range(4, 27):
        cell = ws.cell(r_i, 1)
        cell.fill = FRANJA_ITI_FILL
        cell.border = FRANJA_BOX_BORDER
    c_iti = ws.cell(4, 1, "ITI")
    c_iti.font = Font(name="Ubuntu", size=28, bold=True, color="000000")
    c_iti.alignment = Alignment(horizontal="center", vertical="center")

    matutino_times = [
        (6, "7:00-7:55"),
        (7, "7:55- 8:50"),
        (8, "8:50 - 9 45"),
        (9, "9:45-10:40"),
        (11, "11:10-12:05"),
        (12, "12:05-13:00"),
        (13, "13:00-13:55"),
    ]
    matutino_groups = [
        (3, "ITI 1-1 (sin inglés)", FRANJA_SIN_INGLES_FILL, None, None),
        (10, "ITI 1-2", FRANJA_GROUP_FILL, 7, "Carlos"),
        (17, "ITI 1-3", FRANJA_GROUP_FILL, 7, "Miguel"),
        (24, "ITI 4-1", FRANJA_GROUP_FILL, 8, "Prado"),
        (31, "ITI 4-2", FRANJA_GROUP_FILL, 8, "Miguel"),
        (38, "ITI 7-1", FRANJA_GROUP_FILL, 9, "Claudia"),
        (45, "ITI 7-2", FRANJA_GROUP_FILL, 9, "Pablo"),
    ]

    vespertino_times = [
        (18, "13:00-13:54"),
        (19, "14:00-14:54"),
        (20, "14:55-15:50"),
        (21, "15:50 - 16:44"),
        (22, "16:45-17:39"),
        (24, "18:00-18:54"),
        (25, "18:55-19:49"),
        (26, "19:50-20:44"),
    ]
    vespertino_groups = [
        (3, "ITI INMERSION", FRANJA_GROUP_FILL, 18, "Jonathan"),
        (10, "ITI 3-1 Comparte con ISA", FRANJA_GROUP_FILL, 21, "Ericka"),
    ]

    days_short = ["L", "M", "M", "J", "V"]

    def draw_group_block(
        start_col: int,
        hdr_row: int,
        title: str,
        hdr_fill: PatternFill,
        time_rows: List[Tuple[int, str]],
        receso_row: int,
        eng_row: int | None,
        eng_teacher: str | None,
    ) -> None:
        end_col = start_col + 5
        ws.merge_cells(start_row=hdr_row, start_column=start_col, end_row=hdr_row, end_column=end_col)
        for c_i in range(start_col, end_col + 1):
            c = ws.cell(hdr_row, c_i)
            c.fill = hdr_fill
            c.border = FRANJA_BOX_BORDER
        c_h = ws.cell(hdr_row, start_col, title)
        c_h.font = Font(name="Arial", size=10, bold=True, color="000000")
        c_h.alignment = Alignment(horizontal="center", vertical="center")

        day_row = hdr_row + 1
        c_t0 = ws.cell(day_row, start_col)
        c_t0.fill = FRANJA_TIME_FILL
        c_t0.border = FRANJA_BOX_BORDER
        for idx, d_lbl in enumerate(days_short):
            c_d = ws.cell(day_row, start_col + 1 + idx, d_lbl)
            c_d.fill = FRANJA_DAY_FILL
            c_d.font = Font(name="Arial", size=10, bold=True, color="000000")
            c_d.alignment = Alignment(horizontal="center", vertical="center")
            c_d.border = FRANJA_BOX_BORDER

        for r_i, t_lbl in time_rows:
            c_t = ws.cell(r_i, start_col, t_lbl)
            c_t.fill = FRANJA_TIME_FILL
            c_t.font = Font(name="Arial", size=9, bold=False, color="000000")
            c_t.alignment = Alignment(horizontal="center", vertical="center")
            c_t.border = FRANJA_BOX_BORDER
            for c_i in range(start_col + 1, end_col + 1):
                ws.cell(r_i, c_i).border = FRANJA_BOX_BORDER

        # Fila de Receso
        ws.cell(receso_row, start_col).fill = FRANJA_TIME_FILL
        ws.cell(receso_row, start_col).border = FRANJA_BOX_BORDER
        ws.merge_cells(start_row=receso_row, start_column=start_col + 1, end_row=receso_row, end_column=end_col)
        for c_i in range(start_col + 1, end_col + 1):
            c_r = ws.cell(receso_row, c_i)
            c_r.fill = FRANJA_RECESO_FILL
            c_r.border = FRANJA_BOX_BORDER
        c_rec = ws.cell(receso_row, start_col + 1, "Receso")
        c_rec.font = Font(name="Arial", size=10, bold=False, color="000000")
        c_rec.alignment = Alignment(horizontal="center", vertical="center")

        # Fila de Franja de Inglés asignada
        if eng_row is not None and eng_teacher:
            ws.merge_cells(start_row=eng_row, start_column=start_col + 1, end_row=eng_row, end_column=end_col)
            for c_i in range(start_col + 1, end_col + 1):
                c_e = ws.cell(eng_row, c_i)
                c_e.fill = FRANJA_TEACHER_FILL
                c_e.border = FRANJA_BOX_BORDER
            c_eng = ws.cell(eng_row, start_col + 1, eng_teacher)
            c_eng.font = Font(name="Arial", size=10, bold=True, color="000000")
            c_eng.alignment = Alignment(horizontal="center", vertical="center")

        ws.column_dimensions[get_column_letter(start_col)].width = 13.5
        for c_i in range(start_col + 1, end_col + 1):
            ws.column_dimensions[get_column_letter(c_i)].width = 5.2
        ws.column_dimensions[get_column_letter(end_col + 1)].width = 3.0

    for sc, title, hfill, erow, eteach in matutino_groups:
        draw_group_block(sc, 4, title, hfill, matutino_times, 10, erow, eteach)

    for sc, title, hfill, erow, eteach in vespertino_groups:
        draw_group_block(sc, 16, title, hfill, vespertino_times, 23, erow, eteach)

    ws.column_dimensions["A"].width = 13.0
    ws.column_dimensions["B"].width = 3.0
    for r_i in range(1, 27):
        ws.row_dimensions[r_i].height = 15.0


def export_to_excel(
    instance: TimetableInstance,
    solution: ScheduleSolution,
    output_path: str,
) -> str:
    """Export the 4 mandatory views to a formatted Excel workbook."""
    wb = openpyxl.Workbook()
    by_group_slot, by_teacher_slot, by_room_slot = _build_lookup(instance, solution)

    # 1. Sábana general + Asignación de Docentes (estructura y colores de la hoja "Matriz")
    ws_sabana = wb.active
    ws_sabana.title = "Sabana_General"
    _write_matriz_sheet(ws_sabana, instance, solution)

    # 1b. Franjas de Inglés (transcripción con el mismo diseño del archivo original)
    ws_franjas = wb.create_sheet("Franjas_Ingles")
    _write_franjas_ingles_sheet(ws_franjas)

    # Helper for generic grid sheets (Grupos, Aulas)
    def write_grid_sheet(sheet_name: str, entities: List[Tuple[str, str]], lookup: Dict[Tuple[str, str], List[str]], is_group: bool = False):
        ws = wb.create_sheet(sheet_name)
        cur_row = 1
        for eid, ename in entities:
            ws.cell(cur_row, 1, f"{sheet_name}: {ename}").font = Font(bold=True, size=11, color="1F4E78")
            cur_row += 1
            ws.cell(cur_row, 1, "Horario").fill = HEADER_FILL
            ws.cell(cur_row, 1).font = HEADER_FONT
            for d_idx, d in enumerate(DAYS, 2):
                c = ws.cell(cur_row, d_idx, DAY_NAMES[d])
                c.fill = HEADER_FILL
                c.font = HEADER_FONT
                c.alignment = Alignment(horizontal="center")
            cur_row += 1

            for b in STANDARD_SLOTS:
                ws.cell(cur_row, 1, b["label"]).fill = SUBHEADER_FILL
                ws.cell(cur_row, 1).font = SUBHEADER_FONT
                ws.cell(cur_row, 1).border = THIN_BORDER
                for d_idx, d in enumerate(DAYS, 2):
                    sid = f"{d}_{b['id']}"
                    entries = lookup.get((eid, sid), [])
                    cell = ws.cell(cur_row, d_idx)
                    cell.border = THIN_BORDER
                    cell.alignment = Alignment(wrap_text=True, horizontal="center", vertical="center")
                    if entries:
                        cell.value = "\n---\n".join(entries)
                        cell.fill = ASSIGNED_FILL
                    elif is_group and sid in instance.groups[eid].blocked_slots:
                        cell.value = instance.groups[eid].blocked_reasons.get(sid, "BLOQUEADO")
                        cell.fill = BLOCKED_FILL
                ws.row_dimensions[cur_row].height = 28
                cur_row += 1
            cur_row += 1

        ws.column_dimensions["A"].width = 16
        for d_idx in range(2, 7):
            ws.column_dimensions[get_column_letter(d_idx)].width = 28

    # 2. Horario por Docente — con colores de disponibilidad (verde / rojo)
    ws_doc = wb.create_sheet("Por_Docente")
    cur_row = 1
    for tid, teacher in sorted(instance.teachers.items(), key=lambda x: x[1].name):
        avail_set = set(teacher.available_slots)

        # Encabezado del docente con leyenda de colores
        title_cell = ws_doc.cell(cur_row, 1, f"Docente: {teacher.name}")
        title_cell.font = Font(bold=True, size=11, color="1F4E78")
        # Leyenda
        leg_cell = ws_doc.cell(cur_row, 7,
            "🟢 Asignado y disponible   🔴 Asignado sin disponibilidad   "
            "🟩 Libre disponible   ⬜ No disponible")
        leg_cell.font = Font(italic=True, size=8, color="666666")
        cur_row += 1

        # Fila de días
        hdr = ws_doc.cell(cur_row, 1, "Horario")
        hdr.fill = HEADER_FILL
        hdr.font = HEADER_FONT
        for d_idx, d in enumerate(DAYS, 2):
            c = ws_doc.cell(cur_row, d_idx, DAY_NAMES[d])
            c.fill = HEADER_FILL
            c.font = HEADER_FONT
            c.alignment = Alignment(horizontal="center")
        cur_row += 1

        for b in STANDARD_SLOTS:
            lbl_cell = ws_doc.cell(cur_row, 1, b["label"])
            lbl_cell.fill = SUBHEADER_FILL
            lbl_cell.font = SUBHEADER_FONT
            lbl_cell.border = THIN_BORDER

            for d_idx, d in enumerate(DAYS, 2):
                sid = f"{d}_{b['id']}"
                entries = by_teacher_slot.get((tid, sid), [])
                is_avail = sid in avail_set
                cell = ws_doc.cell(cur_row, d_idx)
                cell.border = THIN_BORDER
                cell.alignment = Alignment(wrap_text=True, horizontal="center", vertical="center")

                if entries:
                    # Slot asignado
                    cell.value = "\n---\n".join(entries)
                    if is_avail:
                        # Verde: asignado y docente tiene disponibilidad
                        cell.fill = TEACHER_ASSIGNED_AVAIL_FILL
                        cell.font = TEACHER_ASSIGNED_AVAIL_FONT
                    else:
                        # Rojo: asignado pero fuera de disponibilidad (violación H4)
                        cell.fill = TEACHER_ASSIGNED_UNAVAIL_FILL
                        cell.font = TEACHER_ASSIGNED_UNAVAIL_FONT
                else:
                    # Slot libre
                    if is_avail:
                        # Verde muy claro: libre pero disponible
                        cell.fill = TEACHER_FREE_AVAIL_FILL
                    else:
                        # Gris: no disponible y sin asignar
                        cell.fill = TEACHER_FREE_UNAVAIL_FILL

            ws_doc.row_dimensions[cur_row].height = 28
            cur_row += 1
        cur_row += 1  # separador entre docentes

    ws_doc.column_dimensions["A"].width = 16
    ws_doc.column_dimensions["G"].width = 55
    for d_idx in range(2, 7):
        ws_doc.column_dimensions[get_column_letter(d_idx)].width = 28

    # 3. Horario por Grupo
    write_grid_sheet(
        "Por_Grupo",
        [(gid, g.name) for gid, g in sorted(instance.groups.items(), key=lambda x: x[1].name)],
        by_group_slot,
        is_group=True,
    )
    # 4. Horario por Aula
    write_grid_sheet(
        "Por_Aula",
        [(rid, r.name) for rid, r in sorted(instance.rooms.items(), key=lambda x: x[1].name)],
        by_room_slot,
    )

    wb.save(output_path)
    return output_path


def export_to_pdf(
    instance: TimetableInstance,
    solution: ScheduleSolution,
    output_path: str,
) -> str:
    """Export the 4 mandatory views to a structured PDF report using ReportLab."""
    doc = SimpleDocTemplate(output_path, pagesize=landscape(letter), leftMargin=24, rightMargin=24, topMargin=24, bottomMargin=24)
    styles = getSampleStyleSheet()
    elements = []
    by_group_slot, by_teacher_slot, by_room_slot = _build_lookup(instance, solution)

    elements.append(Paragraph(f"Reporte de Horarios ITIID — {instance.instance_id}", styles["Title"]))
    elements.append(Paragraph(f"Motor: {solution.solver_name} | Escenario: {solution.scenario} | Estado: {solution.status}", styles["Normal"]))
    elements.append(Spacer(1, 12))

    # 1. Sábana General
    elements.append(Paragraph("1. Sábana General de ITIID", styles["Heading2"]))
    sabana_data = [["Grupo", "Asignatura", "Docente", "Hrs", "Sesiones"]]
    by_course = defaultdict(list)
    for a in solution.assignments:
        by_course[a.course_id].append(a)
    for cid, c in sorted(instance.courses.items(), key=lambda kv: (kv[1].group_id, kv[1].subject_name)):
        g_name = instance.groups[c.group_id].name if c.group_id in instance.groups else c.group_id
        t_name = instance.teachers[c.teacher_id].name if c.teacher_id in instance.teachers else c.teacher_id
        alist = sorted(by_course.get(cid, []), key=lambda x: x.slot_id)
        sched_str = ", ".join(f"{a.slot_id}({a.room_id})" for a in alist)
        sabana_data.append([g_name, c.subject_name[:34], t_name[:18], str(c.hours_per_week), sched_str[:65]])

    tbl = Table(sabana_data, colWidths=[90, 190, 100, 35, 310], repeatRows=1)
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F4E78")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTSIZE", (0, 0), (-1, -1), 7),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F4F7FA")]),
    ]))
    elements.append(tbl)

    def add_grid_section(title: str, entities: List[Tuple[str, str]], lookup: Dict[Tuple[str, str], List[str]]):
        elements.append(PageBreak())
        elements.append(Paragraph(title, styles["Heading2"]))
        for eid, ename in entities:
            elements.append(Paragraph(ename, styles["Heading3"]))
            grid_data = [["Bloque"] + [DAY_NAMES[d] for d in DAYS]]
            for b in STANDARD_SLOTS[:11]:  # B01..B11 main daytime blocks
                row_vals = [b["label"]]
                for d in DAYS:
                    sid = f"{d}_{b['id']}"
                    entries = lookup.get((eid, sid), [])
                    row_vals.append("\n".join(entries)[:55] if entries else "")
                grid_data.append(row_vals)
            t = Table(grid_data, colWidths=[72, 130, 130, 130, 130, 130], repeatRows=1)
            t.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F4E78")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTSIZE", (0, 0), (-1, -1), 6.5),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ]))
            elements.append(t)
            elements.append(Spacer(1, 10))

    # 2. Por Docente
    add_grid_section(
        "2. Horario por Docente",
        [(tid, t.name) for tid, t in sorted(instance.teachers.items(), key=lambda x: x[1].name)],
        by_teacher_slot,
    )
    # 3. Por Grupo
    add_grid_section(
        "3. Horario por Grupo",
        [(gid, g.name) for gid, g in sorted(instance.groups.items(), key=lambda x: x[1].name)],
        by_group_slot,
    )
    # 4. Por Aula
    add_grid_section(
        "4. Horario por Aula",
        [(rid, r.name) for rid, r in sorted(instance.rooms.items(), key=lambda x: x[1].name)],
        by_room_slot,
    )

    doc.build(elements)
    return output_path
