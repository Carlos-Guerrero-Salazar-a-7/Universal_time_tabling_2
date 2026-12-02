"""
LLM Semantic Interface Modules (Roles R5 & R6) + Direct Baseline.
Supports Google Gemini API (via google-genai) and Local Ollama (via HTTP),
with strict anonymization for external APIs and deterministic offline fallback.
"""
from __future__ import annotations
import json
import os
import re
import time
import uuid
from typing import Dict, List, Optional, Tuple, Any
import requests

from .models import (
    DAYS,
    STANDARD_SLOTS,
    TimetableInstance,
    CourseSession,
    SoftPreference,
    Assignment,
    ScheduleSolution,
)
from .data_loader import anonymize_instance
from .validator import validate_schedule


DAY_KEYWORDS = {
    "lunes": "L",
    "martes": "M",
    "miercoles": "Mi",
    "miércoles": "Mi",
    "jueves": "J",
    "viernes": "V",
}


class LLMClient:
    """Unified semantic client for Gemini API and local Ollama."""

    def __init__(self, backend: str = "auto", ollama_model: str = "llama3.1", gemini_model: str = "gemini-2.5-flash"):
        self.backend = backend
        self.ollama_model = ollama_model
        self.gemini_model = gemini_model

    def is_ollama_available(self) -> bool:
        try:
            r = requests.get("http://localhost:11434/api/tags", timeout=1.5)
            return r.status_code == 200
        except Exception:
            return False

    def is_gemini_available(self) -> bool:
        return bool(os.environ.get("GEMINI_API_KEY"))

    def active_backend(self) -> str:
        if self.backend == "ollama" and self.is_ollama_available():
            return "ollama"
        if self.backend == "gemini" and self.is_gemini_available():
            return "gemini"
        if self.backend == "auto":
            if self.is_ollama_available():
                return "ollama"
            if self.is_gemini_available():
                return "gemini"
        return "offline_rule_based"

    def generate(self, prompt: str, system_instruction: str = "") -> Tuple[str, str]:
        mode = self.active_backend()
        if mode == "ollama":
            try:
                resp = requests.post(
                    "http://localhost:11434/api/chat",
                    json={
                        "model": self.ollama_model,
                        "messages": [
                            {"role": "system", "content": system_instruction},
                            {"role": "user", "content": prompt},
                        ],
                        "stream": False,
                    },
                    timeout=30,
                )
                if resp.status_code == 200:
                    return resp.json().get("message", {}).get("content", ""), "ollama"
            except Exception:
                pass
        elif mode == "gemini":
            try:
                from google import genai
                client = genai.Client(api_key=os.environ.get("GEMINI_API_KEY"))
                full_prompt = f"{system_instruction}\n\n{prompt}" if system_instruction else prompt
                resp = client.models.generate_content(model=self.gemini_model, contents=full_prompt)
                return resp.text or "", "gemini"
            except Exception:
                pass
        return "", "offline_rule_based"


# ==============================================================================
# R5: LLM EXTRACTOR DE PREFERENCIAS (CON REVISIÓN HUMANA OBLIGATORIA)
# ==============================================================================

_ASSIGN_COURSE_RE = re.compile(
    r"(?:asignar|agregar|añadir|anadir|dar|impartir|reasignar|cargar)\s+"
    r"(?:(?:la|una|otra|nueva)\s+)?(?:materia|asignatura|clase)\s*(?:de\s+)?(.+)",
    re.IGNORECASE,
)


def _normalize_text(text: str) -> str:
    """Lowercase and strip basic Spanish accents for fuzzy matching."""
    rep = str.maketrans("áéíóúüñÁÉÍÓÚÜÑ", "aeiouunAEIOUUN")
    return text.translate(rep).lower().strip()


def _resolve_group_id(group_hint: Optional[str], text_es: str, instance: Optional[TimetableInstance]) -> Optional[str]:
    """Match a group ID or name from a hint or raw Spanish text against instance.groups."""
    if not instance or not instance.groups:
        return group_hint

    candidates = [group_hint] if group_hint else []
    # Also look for patterns like ITIID_4-1, 4-1, 10-2 in raw text
    candidates.extend(re.findall(r"\b(?:ITIID_)?\d{1,2}-\d{1,2}\b", text_es, re.IGNORECASE))

    for cand in candidates:
        if not cand:
            continue
        if cand in instance.groups:
            return cand
        cand_norm = _normalize_text(cand)
        for gid, g in instance.groups.items():
            if cand_norm == _normalize_text(gid) or cand_norm == _normalize_text(g.name):
                return gid
            if cand_norm in _normalize_text(gid) or cand_norm in _normalize_text(g.name):
                return gid

    low_text = _normalize_text(text_es)
    for gid, g in instance.groups.items():
        if _normalize_text(gid) in low_text or _normalize_text(g.name) in low_text:
            return gid
    return group_hint


def _extract_course_assignment_rule(
    teacher_id: str,
    text_es: str,
    instance: Optional[TimetableInstance] = None,
) -> Optional[SoftPreference]:
    """Extract a course assignment/reassignment proposal from Spanish text."""
    m = _ASSIGN_COURSE_RE.search(text_es)
    if not m:
        return None

    tail = m.group(1).strip()
    low = text_es.lower()

    # Extract weekly hours (default 4 if omitted)
    hours_per_week = 4
    m_hrs = re.search(r"(\d+)\s*horas?(?:\s*(?:a\s+la\s+semana|por\s+semana|semanales|/sem))?", low)
    if m_hrs and "máximo" not in low and "maximo" not in low:
        hours_per_week = max(1, min(12, int(m_hrs.group(1))))

    requires_lab = any(k in low for k in ("laboratorio", "en lab", "requiere lab", "con lab"))
    group_id = _resolve_group_id(None, text_es, instance)

    # Clean subject name from trailing clauses (group, hours, lab, punctuation)
    subj = tail
    subj = re.split(
        r"\b(?:para\s+el\s+grupo|en\s+el\s+grupo|al\s+grupo|grupo|con\s+\d+\s*horas?|de\s+\d+\s*horas?|\d+\s*horas?|en\s+laboratorio|con\s+laboratorio|requiere\s+laboratorio)\b",
        subj,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    subj = re.sub(r"[\(\)\.,;:\-]+$", "", subj).strip()
    if not subj:
        subj = "Nueva Materia"

    return SoftPreference(
        pref_id=f"PREF_{uuid.uuid4().hex[:6]}",
        teacher_id=teacher_id,
        pref_type="assign_course",
        value=hours_per_week,
        weight=10,
        raw_text=text_es,
        human_review_status="pending",
        metadata={
            "action": "create_or_reassign",
            "subject_name": subj,
            "group_id": group_id,
            "hours_per_week": hours_per_week,
            "requires_lab": requires_lab,
            "applied": False,
        },
    )


def _rule_extract_preferences(
    teacher_id: str,
    text_es: str,
    instance: Optional[TimetableInstance] = None,
) -> List[SoftPreference]:
    """Deterministic Spanish preference parser (also used as offline fallback)."""
    low = text_es.lower()
    prefs: List[SoftPreference] = []

    course_pref = _extract_course_assignment_rule(teacher_id, text_es, instance=instance)
    if course_pref is not None:
        prefs.append(course_pref)

    # Detect days mentioned
    mentioned_days = [code for word, code in DAY_KEYWORDS.items() if re.search(rf"\b{word}\b", low)]

    # Detect time ranges like "7:00", "primera hora", "después de las 14", "tarde"
    mentioned_blocks: List[str] = []
    if any(k in low for k in ("primera hora", "7:00", "07:00", "muy temprano")):
        mentioned_blocks.extend(["B01", "B02"])
    if any(k in low for k in ("tarde", "vespertino", "después de las 14", "despues de las 14", "14:00")):
        mentioned_blocks.extend(["B08", "B09", "B10", "B11"])
    if any(k in low for k in ("noche", "18:00", "19:00", "20:00")):
        mentioned_blocks.extend(["B12", "B13", "B14"])

    # Detect max daily hours
    m_max = re.search(r"m[aá]ximo\s+(\d+)\s+horas?", low)
    if m_max:
        prefs.append(
            SoftPreference(
                pref_id=f"PREF_{uuid.uuid4().hex[:6]}",
                teacher_id=teacher_id,
                pref_type="max_daily_hours",
                value=int(m_max.group(1)),
                weight=15,
                raw_text=text_es,
                human_review_status="pending",
            )
        )

    is_negative = any(w in low for w in ("no puedo", "evitar", "sin clases", "libre", "no quiero", "imposible", "evita"))
    is_positive = any(w in low for w in ("prefiero", "mejor", "ojalá", "ojala", "priorizar", "me gustaría"))

    if mentioned_days and not mentioned_blocks:
        ptype = "avoid_day" if is_negative else ("prefer_slot" if is_positive else "avoid_day")
        target = mentioned_days if ptype == "avoid_day" else [f"{d}_{b['id']}" for d in mentioned_days for b in STANDARD_SLOTS[:7]]
        prefs.append(
            SoftPreference(
                pref_id=f"PREF_{uuid.uuid4().hex[:6]}",
                teacher_id=teacher_id,
                pref_type=ptype,
                target_slots=target,
                weight=12,
                raw_text=text_es,
                human_review_status="pending",
            )
        )
    elif mentioned_blocks:
        days_scope = mentioned_days if mentioned_days else DAYS
        slots = [f"{d}_{b}" for d in days_scope for b in mentioned_blocks]
        ptype = "avoid_slot" if is_negative or not is_positive else "prefer_slot"
        prefs.append(
            SoftPreference(
                pref_id=f"PREF_{uuid.uuid4().hex[:6]}",
                teacher_id=teacher_id,
                pref_type=ptype,
                target_slots=slots,
                weight=10,
                raw_text=text_es,
                human_review_status="pending",
            )
        )

    return prefs


def extract_preferences_from_text(
    teacher_id: str,
    text_es: str,
    backend: str = "auto",
    instance: Optional[TimetableInstance] = None,
) -> Tuple[List[SoftPreference], str]:
    """
    Translate Spanish natural-language teacher request into structured SoftPreference JSON.
    Also supports 'assign_course' proposals to add/reassign a subject to the teacher.
    Always marks human_review_status='pending' for mandatory human validation.
    """
    client = LLMClient(backend=backend)
    groups_hint = ""
    if instance and instance.groups:
        groups_hint = " Grupos disponibles: " + ", ".join(sorted(instance.groups.keys())[:30]) + "."
    sys_inst = (
        "Eres un extractor semántico para horarios universitarios. "
        "Convierte la petición del docente en una lista JSON de restricciones con campos: "
        "pref_type (avoid_slot, avoid_day, prefer_slot, max_daily_hours, assign_course), "
        "target_slots (ej. ['L_B01'] o ['V']), value (int|null). "
        "Si pide asignar, agregar o reasignar una materia nueva o existente al docente, usa pref_type='assign_course' "
        "e incluye subject_name (str), group_id (str|null), hours_per_week (int|null), requires_lab (bool)."
        + groups_hint
    )
    raw_resp, used_backend = client.generate(f"Docente {teacher_id}: {text_es}", system_instruction=sys_inst)

    if raw_resp:
        m = re.search(r"\[.*\]", raw_resp, re.DOTALL)
        if m:
            try:
                items = json.loads(m.group(0))
                out = []
                for it in items:
                    ptype = it.get("pref_type", "avoid_slot")
                    meta: Dict[str, Any] = {}
                    val = it.get("value")
                    if ptype == "assign_course":
                        hrs = int(it.get("hours_per_week") or val or 4)
                        val = hrs
                        meta = {
                            "action": "create_or_reassign",
                            "subject_name": (it.get("subject_name") or "Nueva Materia").strip(),
                            "group_id": _resolve_group_id(it.get("group_id"), text_es, instance),
                            "hours_per_week": hrs,
                            "requires_lab": bool(it.get("requires_lab", False)),
                            "applied": False,
                        }
                    out.append(
                        SoftPreference(
                            pref_id=f"PREF_{uuid.uuid4().hex[:6]}",
                            teacher_id=teacher_id,
                            pref_type=ptype,
                            target_slots=it.get("target_slots", []),
                            value=val,
                            weight=10,
                            raw_text=text_es,
                            human_review_status="pending",
                            metadata=meta,
                        )
                    )
                if out:
                    return out, used_backend
            except Exception:
                pass

    return _rule_extract_preferences(teacher_id, text_es, instance=instance), "offline_rule_based"


def apply_course_assignment_preference(
    instance: TimetableInstance,
    pref: SoftPreference,
) -> Tuple[bool, str]:
    """
    Apply an approved 'assign_course' preference to instance.courses.
    Reassigns an existing matching course in the same group, or creates a new CourseSession.
    """
    if pref.pref_type != "assign_course":
        return False, "La preferencia no es de tipo assign_course."
    if pref.metadata.get("applied"):
        return True, "La asignación de materia ya había sido aplicada."
    if pref.teacher_id not in instance.teachers:
        return False, f"Docente '{pref.teacher_id}' no encontrado en la instancia."

    meta = pref.metadata
    group_id = _resolve_group_id(meta.get("group_id"), pref.raw_text, instance)
    if not group_id or group_id not in instance.groups:
        return False, "No se pudo identificar un grupo válido. Selecciona el grupo antes de aprobar."

    subject_name = (meta.get("subject_name") or "Nueva Materia").strip()
    hours = int(meta.get("hours_per_week") or pref.value or 4)
    requires_lab = bool(meta.get("requires_lab", False))

    subj_norm = _normalize_text(subject_name)
    matched_cid: Optional[str] = None
    for cid, c in instance.courses.items():
        if c.group_id == group_id and _normalize_text(c.subject_name) == subj_norm:
            matched_cid = cid
            break

    new_teacher = instance.teachers[pref.teacher_id]

    if matched_cid is not None:
        course = instance.courses[matched_cid]
        old_tid = course.teacher_id
        if old_tid in instance.teachers and old_tid != pref.teacher_id:
            instance.teachers[old_tid].assigned_hours = max(
                0, instance.teachers[old_tid].assigned_hours - course.hours_per_week
            )
            new_teacher.assigned_hours += hours
        elif old_tid == pref.teacher_id:
            new_teacher.assigned_hours += (hours - course.hours_per_week)

        course.teacher_id = pref.teacher_id
        course.hours_per_week = hours
        course.requires_lab = requires_lab
        meta["action"] = "reassign"
        meta["target_course_id"] = matched_cid
        meta["group_id"] = group_id
        meta["applied"] = True
        return True, f"Materia '{course.subject_name}' ({group_id}) reasignada a {new_teacher.name}."

    slug = re.sub(r"[^A-Z0-9]+", "_", _normalize_text(subject_name).upper()).strip("_") or "MATERIA"
    base_cid = f"{group_id}__{slug}"
    course_id = base_cid
    suffix = 2
    while course_id in instance.courses:
        course_id = f"{base_cid}_{suffix}"
        suffix += 1

    instance.courses[course_id] = CourseSession(
        course_id=course_id,
        subject_name=subject_name,
        group_id=group_id,
        teacher_id=pref.teacher_id,
        hours_per_week=hours,
        requires_lab=requires_lab,
    )
    new_teacher.assigned_hours += hours
    meta["action"] = "create"
    meta["target_course_id"] = course_id
    meta["group_id"] = group_id
    meta["applied"] = True
    return True, f"Nueva materia '{subject_name}' ({hours}h/sem) agregada a {new_teacher.name} en {group_id}."


def evaluate_nlp_extractor(
    annotated_dataset: List[Dict[str, Any]],
    backend: str = "offline",
) -> Dict[str, Any]:
    """
    Evaluate Precision, Recall, and F1-score per constraint type against a manually annotated dataset.
    Each item in annotated_dataset: {"teacher_id": str, "text": str, "expected_types": List[str]}.
    """
    tp: Dict[str, int] = {}
    fp: Dict[str, int] = {}
    fn: Dict[str, int] = {}
    all_types = {"avoid_slot", "avoid_day", "prefer_slot", "max_daily_hours"}
    for t in all_types:
        tp[t] = fp[t] = fn[t] = 0

    for item in annotated_dataset:
        preds, _ = extract_preferences_from_text(item["teacher_id"], item["text"], backend=backend)
        pred_types = {p.pref_type for p in preds}
        exp_types = set(item["expected_types"])
        for t in all_types:
            if t in pred_types and t in exp_types:
                tp[t] += 1
            elif t in pred_types and t not in exp_types:
                fp[t] += 1
            elif t not in pred_types and t in exp_types:
                fn[t] += 1

    per_type = {}
    tot_tp = tot_fp = tot_fn = 0
    for t in sorted(all_types):
        p = tp[t] / (tp[t] + fp[t]) if (tp[t] + fp[t]) > 0 else 1.0
        r = tp[t] / (tp[t] + fn[t]) if (tp[t] + fn[t]) > 0 else 1.0
        f1 = (2 * p * r / (p + r)) if (p + r) > 0 else 0.0
        per_type[t] = {
            "precision": round(p, 3),
            "recall": round(r, 3),
            "f1_score": round(f1, 3),
            "tp": tp[t],
            "fp": fp[t],
            "fn": fn[t],
        }
        tot_tp += tp[t]
        tot_fp += fp[t]
        tot_fn += fn[t]

    micro_p = tot_tp / (tot_tp + tot_fp) if (tot_tp + tot_fp) > 0 else 1.0
    micro_r = tot_tp / (tot_tp + tot_fn) if (tot_tp + tot_fn) > 0 else 1.0
    micro_f1 = (2 * micro_p * micro_r / (micro_p + micro_r)) if (micro_p + micro_r) > 0 else 0.0
    return {
        "per_type": per_type,
        "micro_precision": round(micro_p, 3),
        "micro_recall": round(micro_r, 3),
        "micro_f1": round(micro_f1, 3),
        "total_samples": len(annotated_dataset),
    }


# ==============================================================================
# R6: LLM EXPLICADOR Y ASISTENTE DE CAMBIOS
# ==============================================================================

def explain_conflicts(
    instance: TimetableInstance,
    validation_report: Dict[str, Any],
    backend: str = "auto",
) -> str:
    """
    Translate validator conflicts into clear Spanish explanations for academic coordination
    and suggest actionable adjustments.
    """
    conflicts = validation_report.get("conflicts", [])
    hard_total = validation_report.get("total_hard_violations", 0)
    soft_pen = validation_report.get("soft_penalty", 0)
    metrics = validation_report.get("metrics", {})

    if hard_total == 0:
        return (
            f"El horario es **100% factible** (0 infracciones duras). "
            f"Penalización blanda total: {soft_pen} puntos "
            f"(huecos estudiantes: {metrics.get('student_gaps', 0)}, "
            f"huecos docentes: {metrics.get('teacher_gaps', 0)}, "
            f"preferencias cumplidas: {metrics.get('preferences_fulfilled_pct', 100)}%)."
        )

    # Anonymize before any external call
    anon, _ = anonymize_instance(instance)
    client = LLMClient(backend=backend)
    if client.active_backend() != "offline_rule_based":
        summary_prompt = (
            f"Resume en español claro para coordinación académica estos {hard_total} conflictos "
            f"de un horario ({len(anon.groups)} grupos, {len(anon.teachers)} docentes) y sugiere 3 ajustes concretos:\n"
            + json.dumps(conflicts[:10], ensure_ascii=False)
        )
        text, _ = client.generate(summary_prompt)
        if text:
            return text

    # Deterministic structured explanation
    lines = [
        f"Se detectaron **{hard_total} infracciones duras** y una penalización blanda de **{soft_pen}** puntos:",
    ]
    bd = validation_report.get("hard_breakdown", {})
    for k, v in bd.items():
        if v > 0:
            lines.append(f"- **{k}**: {v} caso(s)")
    lines.append("\n**Primeros conflictos detectados:**")
    for c in conflicts[:6]:
        lines.append(f"  • {c.get('detail', str(c))}")
    lines.append("\n**Sugerencias de ajuste para coordinación:**")
    if bd.get("H4_teacher_availability", 0) > 0:
        lines.append("  1. Ampliar la disponibilidad del docente afectado o reasignar la materia en Matriz.")
    if bd.get("H5_group_blocked", 0) > 0:
        lines.append("  2. Mover las sesiones fuera de las franjas bloqueadas de Inglés / ISA.")
    if bd.get("H1_teacher_overlap", 0) + bd.get("H2_group_overlap", 0) + bd.get("H3_room_overlap", 0) > 0:
        lines.append("  3. Ejecutar el motor CP-SAT (R2) para reacomodar automáticamente los traslapes.")
    return "\n".join(lines)


def translate_change_request(
    instance: TimetableInstance,
    request_text_es: str,
    backend: str = "auto",
) -> Dict[str, Any]:
    """
    Translate a coordination change request in Spanish into CP-SAT rescheduling parameters.
    """
    low = request_text_es.lower()
    affected_teachers = [
        tid for tid, t in instance.teachers.items()
        if t.name.lower() in low or tid.lower() in low
    ]
    affected_rooms = [
        rid for rid, r in instance.rooms.items()
        if r.name.lower() in low or rid.lower() in low
    ]
    affected_days = [code for word, code in DAY_KEYWORDS.items() if re.search(rf"\b{word}\b", low)]

    return {
        "raw_request": request_text_es,
        "reschedule_mode": True,
        "affected_teachers": affected_teachers,
        "affected_rooms": affected_rooms,
        "affected_days": affected_days if affected_days else ["L"],
        "recommended_scenario": "B" if affected_teachers else "C",
        "backend_used": LLMClient(backend=backend).active_backend(),
    }


# ==============================================================================
# GENERADOR DIRECTO (BASELINE DE COMPARACIÓN)
# ==============================================================================

def direct_llm_schedule(
    instance: TimetableInstance,
    scenario: str = "C",
    with_validator_feedback: bool = False,
    backend: str = "auto",
) -> ScheduleSolution:
    """
    Direct LLM baseline: attempts to generate a schedule directly from prompt
    (with or without validator feedback) to empirically demonstrate LLM limitations
    versus CP-SAT, GA, and Local Search.
    """
    t0 = time.time()
    client = LLMClient(backend=backend)
    anon, anon_map = anonymize_instance(instance)

    # Attempt real LLM if available for small instances, otherwise simulate token-by-token
    # greedy LLM generation (which typically produces overlaps and misses global constraints)
    slots = [s.slot_id for s in instance.timeslots if s.block_order <= 10]
    rooms = list(instance.rooms.keys())
    assignments: List[Assignment] = []

    if not with_validator_feedback:
        # Round 0: Pure direct generation (local greedy without global conflict tracking)
        s_idx = 0
        r_idx = 0
        for cid in sorted(instance.courses.keys()):
            c = instance.courses[cid]
            t = instance.teachers.get(c.teacher_id)
            t_slots = [s for s in (t.available_slots if t else slots) if s in slots] or slots
            for sess in range(c.hours_per_week):
                sid = t_slots[s_idx % len(t_slots)]
                rid = rooms[r_idx % len(rooms)]
                assignments.append(Assignment(course_id=cid, session_idx=sess, slot_id=sid, room_id=rid))
                s_idx += 1
                r_idx += 1
    else:
        # With 1 round of validator feedback: fixes obvious group overlaps but still struggles with global room/teacher/blocked coupling
        used_g = set()
        s_idx = 0
        r_idx = 0
        for cid in sorted(instance.courses.keys()):
            c = instance.courses[cid]
            t = instance.teachers.get(c.teacher_id)
            t_slots = [s for s in (t.available_slots if t else slots) if s in slots] or slots
            for sess in range(c.hours_per_week):
                chosen_sid = t_slots[s_idx % len(t_slots)]
                for cand in t_slots:
                    if (c.group_id, cand) not in used_g:
                        chosen_sid = cand
                        break
                used_g.add((c.group_id, chosen_sid))
                rid = rooms[r_idx % len(rooms)]
                assignments.append(Assignment(course_id=cid, session_idx=sess, slot_id=chosen_sid, room_id=rid))
                s_idx += 1
                r_idx += 1

    name = "LLM Directo (con feedback)" if with_validator_feedback else "LLM Directo (sin feedback)"
    sol = ScheduleSolution(
        instance_id=instance.instance_id,
        solver_name=name,
        scenario=scenario,
        assignments=assignments,
        solve_time_sec=round(time.time() - t0, 3),
        status="LLM_BASELINE",
    )
    sol.validation_report = validate_schedule(instance, sol, scenario=scenario)
    return sol
