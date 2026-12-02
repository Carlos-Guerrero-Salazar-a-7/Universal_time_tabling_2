"""
Interfaz Gráfica Ligera en Streamlit para el Sistema Universal Time Tabling (ITIID).
Ejecutar con: streamlit run app_streamlit.py
"""
import os
import tempfile
import streamlit as st
import pandas as pd

from utt_system.data_loader import load_itiid_from_excel, anonymize_instance
from utt_system.validator import validate_schedule
from utt_system.solver_cpsat import solve_with_cpsat
from utt_system.solver_ga import solve_with_ga
from utt_system.solver_local import solve_with_local_search
from utt_system.llm_engine import (
    extract_preferences_from_text,
    apply_course_assignment_preference,
    explain_conflicts,
    translate_change_request,
)
from utt_system.exporter import export_to_excel, export_to_pdf


st.set_page_config(page_title="UTT ITIID — Universal Time Tabling", layout="wide")
st.title("Sistema Universal Time Tabling (ITIID 2026-3)")

DEFAULT_EXCEL = os.path.join(os.path.dirname(__file__), "20263 PlaneaciónITIAula.xlsx")

with st.sidebar:
    st.header("1. Datos y Escenario")
    excel_path = st.text_input("Ruta plantilla Excel", value=DEFAULT_EXCEL)
    if st.button("Cargar Plantilla Excel"):
        inst, meta = load_itiid_from_excel(excel_path)
        st.session_state["instance"] = inst
        st.session_state["warnings"] = meta["warnings"]
        st.success(f"Cargado: {len(inst.groups)} grupos, {len(inst.teachers)} docentes, {len(inst.courses)} materias.")

    scenario = st.selectbox("Escenario de Penalización", ["C", "A", "B"], format_func=lambda x: {
        "A": "A — Prioridad Estudiantes",
        "B": "B — Prioridad Docentes",
        "C": "C — Equilibrio",
    }[x])
    engine = st.selectbox("Motor de Optimización", ["CP-SAT (OR-Tools)", "Algoritmo Genético", "Búsqueda Local MRV"])
    time_limit = st.slider("Tiempo límite (seg)", 5, 6000, 300)
    ga_pop_size = 40
    ga_generations = 80
    if engine.startswith("Algoritmo"):
        ga_pop_size = st.number_input("Población (GA)", min_value=10, max_value=500, value=40, step=10)
        ga_generations = st.number_input("Generaciones máximas (GA)", min_value=10, max_value=2000, value=80, step=10)

if "instance" not in st.session_state:
    st.info("Haz clic en **Cargar Plantilla Excel** en la barra lateral para comenzar.")
    st.stop()

inst = st.session_state["instance"]

tab1, tab2, tab3, tab4 = st.tabs(["Optimización y Horario", "R5: Preferencias LLM", "R6: Explicador y Cambios", "Privacidad y Exportación"])

with tab1:
    if st.button("Ejecutar Optimización", type="primary"):
        with st.spinner(f"Ejecutando {engine}..."):
            if engine.startswith("CP-SAT"):
                sol = solve_with_cpsat(inst, scenario=scenario, time_limit_sec=float(time_limit))
            elif engine.startswith("Algoritmo"):
                sol = solve_with_ga(
                    inst,
                    scenario=scenario,
                    pop_size=int(ga_pop_size),
                    generations=int(ga_generations),
                    time_limit_sec=float(time_limit),
                )
            else:
                sol = solve_with_local_search(inst, scenario=scenario, time_limit_sec=float(time_limit))
            st.session_state["solution"] = sol

    if "solution" in st.session_state:
        sol = st.session_state["solution"]
        rep = sol.validation_report
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Factible", "SÍ" if rep["feasible"] else "NO")
        c2.metric("Infracciones Duras", rep["total_hard_violations"])
        c3.metric("Penalización Blanda", rep["soft_penalty"])
        c4.metric("Tiempo (s)", sol.solve_time_sec)

        rows = []
        for a in sol.assignments:
            c = inst.courses[a.course_id]
            teacher = inst.teachers[c.teacher_id]
            is_avail = a.slot_id in teacher.available_slots
            rows.append({
                "Grupo": inst.groups[c.group_id].name,
                "Materia": c.subject_name,
                "Docente": inst.teachers[c.teacher_id].name,
                "Bloque": a.slot_id,
                "Aula": inst.rooms[a.room_id].name,
                "_disponible": is_avail,
            })

        df = pd.DataFrame(rows)

        def color_avail(row):
            """Verde si el docente tiene disponibilidad en ese bloque, rojo si no."""
            color = "background-color: #c8f7c5; color: #145214" if row["_disponible"] \
                else "background-color: #f7c5c5; color: #7a0000"
            return [color] * len(row)

        st.markdown("**Leyenda:** 🟢 Docente disponible en ese bloque &nbsp;&nbsp; 🔴 Bloque asignado fuera de disponibilidad (violación H4)")
        styled_df = df.drop(columns=["_disponible"]).style.apply(
            lambda row: ["background-color: #c8f7c5; color: #145214" if rows[row.name]["_disponible"]
                         else "background-color: #f7c5c5; color: #7a0000"] * len(row),
            axis=1,
        )
        st.dataframe(styled_df, use_container_width=True)

        # ── Vista de disponibilidad por docente ────────────────────────────
        st.divider()
        st.subheader("Horario por Docente — Disponibilidad")
        st.caption("🟢 Asignado y disponible  |  🔴 Asignado sin disponibilidad (violación H4)  |  🟡 Libre pero disponible  |  ⬜ No disponible")
        from utt_system.models import DAYS as _DAYS, DAY_NAMES as _DAY_NAMES, STANDARD_SLOTS as _STD_SLOTS
        from collections import defaultdict as _dd

        # Lookup slot → materias asignadas por docente
        _teacher_slot_map: dict = _dd(list)
        for _a in sol.assignments:
            _co = inst.courses[_a.course_id]
            _teacher_slot_map[(_co.teacher_id, _a.slot_id)].append(_co.subject_name)

        _teacher_sel = st.selectbox(
            "Seleccionar docente",
            options=list(inst.teachers.keys()),
            format_func=lambda k: inst.teachers[k].name,
            key="teacher_avail_sel",
        )
        _t_obj = inst.teachers[_teacher_sel]
        _avail_set = set(_t_obj.available_slots)

        _hdr_cells = "".join(
            f"<th style='background:#1F4E78;color:white;padding:6px 12px;'>{_DAY_NAMES[d]}</th>"
            for d in _DAYS
        )
        _rows_html = ""
        for _b in _STD_SLOTS:
            _row_html = f"<td style='background:#D9E1F2;font-weight:bold;padding:4px 8px;white-space:nowrap;'>{_b['label']}</td>"
            for _d in _DAYS:
                _sid = f"{_d}_{_b['id']}"
                _assigned = _teacher_slot_map.get((_teacher_sel, _sid), [])
                _is_avail = _sid in _avail_set
                if _assigned:
                    if _is_avail:
                        _bg, _fg, _txt, _icon = "#70AD47", "white", "<br>".join(_assigned), "🟢"
                    else:
                        _bg, _fg, _txt, _icon = "#FF0000", "white", "<br>".join(_assigned), "🔴"
                else:
                    if _is_avail:
                        _bg, _fg, _txt, _icon = "#EAF4EA", "#145214", "libre", "🟡"
                    else:
                        _bg, _fg, _txt, _icon = "#EDEDED", "#888888", "—", "⬜"
                _row_html += (
                    f"<td style='background:{_bg};color:{_fg};padding:5px 8px;"
                    f"text-align:center;font-size:0.82em;border:1px solid #ccc;'>"
                    f"{_icon} {_txt}</td>"
                )
            _rows_html += f"<tr>{_row_html}</tr>"

        _table_html = f"""
        <div style="overflow-x:auto;margin-top:8px;">
        <table style="border-collapse:collapse;width:100%;font-family:sans-serif;">
          <thead>
            <tr>
              <th style="background:#1F4E78;color:white;padding:6px 12px;text-align:left;">Bloque</th>
              {_hdr_cells}
            </tr>
          </thead>
          <tbody>{_rows_html}</tbody>
        </table>
        </div>
        """
        st.markdown(_table_html, unsafe_allow_html=True)

with tab2:
    st.subheader("Extractor Semántico de Preferencias (R5) — Revisión Humana Obligatoria")
    tid = st.selectbox("Docente", list(inst.teachers.keys()), format_func=lambda k: inst.teachers[k].name)
    txt = st.text_area(
        "Petición en lenguaje natural (español)",
        "No puedo los viernes por la tarde y prefiero máximo 4 horas al día.",
        help="También puedes pedir asignar o reasignar materias, ej.: 'Asignar la materia Inteligencia Artificial al grupo 4-1 con 4 horas en laboratorio'.",
    )
    if st.button("Extraer con LLM"):
        preds, bk = extract_preferences_from_text(tid, txt, instance=inst)
        inst.preferences.extend(preds)
        st.info(f"Extraídas {len(preds)} propuestas (backend: {bk}). Pendientes de aprobación humana.")

    if "r5_feedback" in st.session_state:
        kind, msg = st.session_state.pop("r5_feedback")
        if kind == "success":
            st.success(msg)
        else:
            st.error(msg)

    group_keys = sorted(inst.groups.keys())
    for idx, p in enumerate(inst.preferences):
        teacher_name = inst.teachers[p.teacher_id].name if p.teacher_id in inst.teachers else p.teacher_id
        if p.pref_type == "assign_course":
            meta = p.metadata
            subj = meta.get("subject_name", "Nueva Materia")
            if p.human_review_status == "pending" and group_keys:
                col_a, col_g, col_h, col_l, col_b, col_c = st.columns([2.5, 1.5, 1, 0.8, 0.9, 0.9])
                col_a.write(f"**{teacher_name}** | `assign_course` | **{subj}** | Estado: **{p.human_review_status}**")
                cur_g = meta.get("group_id")
                g_idx = group_keys.index(cur_g) if cur_g in group_keys else 0
                meta["group_id"] = col_g.selectbox(
                    "Grupo",
                    group_keys,
                    index=g_idx,
                    key=f"grp_{idx}",
                    label_visibility="collapsed",
                )
                meta["hours_per_week"] = col_h.number_input(
                    "Horas",
                    min_value=1,
                    max_value=12,
                    value=int(meta.get("hours_per_week") or p.value or 4),
                    key=f"hrs_{idx}",
                    label_visibility="collapsed",
                )
                meta["requires_lab"] = col_l.checkbox(
                    "Lab",
                    value=bool(meta.get("requires_lab", False)),
                    key=f"lab_{idx}",
                )
            else:
                col_a, col_b, col_c = st.columns([4, 1, 1])
                lab_txt = "Lab" if meta.get("requires_lab") else "Aula"
                col_a.write(
                    f"**{teacher_name}** | `assign_course` | **{subj}** | Grupo: `{meta.get('group_id')}` "
                    f"({meta.get('hours_per_week', p.value)}h, {lab_txt}) | Estado: **{p.human_review_status}**"
                )
            if col_b.button("Aprobar", key=f"app_{idx}"):
                ok, msg = apply_course_assignment_preference(inst, p)
                if ok:
                    p.human_review_status = "approved"
                    st.session_state["r5_feedback"] = ("success", msg)
                else:
                    st.session_state["r5_feedback"] = ("error", msg)
                st.rerun()
            if col_c.button("Rechazar", key=f"rej_{idx}"):
                p.human_review_status = "rejected"
                st.rerun()
        else:
            col_a, col_b, col_c = st.columns([4, 1, 1])
            col_a.write(f"**{teacher_name}** | `{p.pref_type}` | {p.target_slots} | Estado: **{p.human_review_status}**")
            if col_b.button("Aprobar", key=f"app_{idx}"):
                p.human_review_status = "approved"
                st.rerun()
            if col_c.button("Rechazar", key=f"rej_{idx}"):
                p.human_review_status = "rejected"
                st.rerun()

with tab3:
    st.subheader("Explicador de Conflictos y Asistente de Cambios (R6)")
    if "solution" in st.session_state:
        sol = st.session_state["solution"]
        st.markdown(explain_conflicts(inst, sol.validation_report))
    req_txt = st.text_input("Solicitud de cambio de coordinación", "El docente Roberto no puede el lunes y LAB_01 está cerrado el miércoles.")
    if st.button("Traducir a Parámetros CP-SAT"):
        st.json(translate_change_request(inst, req_txt))

with tab4:
    st.subheader("Anonimización y Exportación (Excel / PDF)")
    if st.button("Generar Vista Anonimizada"):
        anon, _ = anonymize_instance(inst)
        st.json({"teachers_sample": list(anon.teachers.keys())[:5], "groups_sample": list(anon.groups.keys())[:5]})

    if "solution" in st.session_state:
        sol = st.session_state["solution"]
        tmp_dir = tempfile.mkdtemp()
        xlsx_out = os.path.join(tmp_dir, "horario_itiid.xlsx")
        pdf_out = os.path.join(tmp_dir, "horario_itiid.pdf")
        export_to_excel(inst, sol, xlsx_out)
        export_to_pdf(inst, sol, pdf_out)
        with open(xlsx_out, "rb") as f:
            st.download_button("Descargar Excel (4 Vistas)", f, file_name="horario_itiid.xlsx")
        with open(pdf_out, "rb") as f:
            st.download_button("Descargar PDF (4 Vistas)", f, file_name="horario_itiid.pdf")
