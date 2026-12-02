"""
Canonical data models for the Universal Time Tabling (UTT) system.
"""
from __future__ import annotations
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional, Tuple, Any
import json


DAYS = ["L", "M", "Mi", "J", "V"]
DAY_NAMES = {
    "L": "Lunes",
    "M": "Martes",
    "Mi": "Miércoles",
    "J": "Jueves",
    "V": "Viernes",
}

# Standard ITIID time blocks (excluding recess 10:40-11:10 and 13:55-14:00)
STANDARD_SLOTS = [
    {"id": "B01", "label": "07:00-07:55", "shift": "matutino", "order": 0},
    {"id": "B02", "label": "07:55-08:50", "shift": "matutino", "order": 1},
    {"id": "B03", "label": "08:50-09:45", "shift": "matutino", "order": 2},
    {"id": "B04", "label": "09:45-10:40", "shift": "matutino", "order": 3},
    # Receso 10:40-11:10
    {"id": "B05", "label": "11:10-12:05", "shift": "matutino", "order": 4},
    {"id": "B06", "label": "12:05-13:00", "shift": "matutino", "order": 5},
    {"id": "B07", "label": "13:00-13:55", "shift": "matutino", "order": 6},
    # Cambio de turno 13:55-14:00
    {"id": "B08", "label": "14:00-14:55", "shift": "vespertino", "order": 7},
    {"id": "B09", "label": "14:55-15:50", "shift": "vespertino", "order": 8},
    {"id": "B10", "label": "15:50-16:45", "shift": "vespertino", "order": 9},
    {"id": "B11", "label": "16:45-17:40", "shift": "vespertino", "order": 10},
    {"id": "B12", "label": "18:00-18:55", "shift": "nocturno", "order": 11},
    {"id": "B13", "label": "18:55-19:50", "shift": "nocturno", "order": 12},
    {"id": "B14", "label": "19:50-20:45", "shift": "nocturno", "order": 13},
]


@dataclass
class TimeSlot:
    slot_id: str          # e.g. "L_B01"
    day: str              # "L", "M", "Mi", "J", "V"
    block_id: str         # "B01".."B14"
    label: str            # "07:00-07:55"
    shift: str            # "matutino", "vespertino", "nocturno"
    day_index: int        # 0..4
    block_order: int      # 0..13


@dataclass
class Teacher:
    teacher_id: str
    name: str
    contract_type: str    # "PTC" (tiempo completo) or "PA" (asignatura)
    assigned_hours: int
    available_slots: List[str] = field(default_factory=list)
    preferred_slots: List[str] = field(default_factory=list)
    avoid_slots: List[str] = field(default_factory=list)
    max_daily_hours: int = 6


@dataclass
class Group:
    group_id: str
    name: str
    cuatrimestre: int
    student_count: int
    shift: str            # "matutino" or "vespertino"
    blocked_slots: List[str] = field(default_factory=list)   # English / shared program locks
    blocked_reasons: Dict[str, str] = field(default_factory=dict)


@dataclass
class Room:
    room_id: str
    name: str
    room_type: str        # "aula" or "laboratorio"
    capacity: int
    available_slots: List[str] = field(default_factory=list)


@dataclass
class CourseSession:
    course_id: str        # e.g. "ITIID_1-1__FISICA"
    subject_name: str
    group_id: str
    teacher_id: str
    hours_per_week: int
    requires_lab: bool = False
    is_shared: bool = False
    shared_note: str = ""
    max_consecutive_per_day: int = 2
    fixed_slots: List[Dict[str, str]] = field(default_factory=list)  # [{"slot_id": ..., "room_id": ...}]


@dataclass
class SoftPreference:
    pref_id: str
    teacher_id: str
    pref_type: str        # "avoid_slot", "prefer_slot", "max_daily_hours", "compact_schedule", "avoid_day", "assign_course"
    target_slots: List[str] = field(default_factory=list)
    value: Optional[int] = None
    weight: int = 10
    raw_text: str = ""
    human_review_status: str = "approved"  # "pending", "approved", "rejected"
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ScenarioWeights:
    name: str             # "A_estudiantes", "B_docentes", "C_equilibrio"
    student_gap_weight: int = 10
    teacher_gap_weight: int = 10
    excessive_daily_weight: int = 15
    consecutive_excess_weight: int = 12
    daily_balance_weight: int = 35
    daily_avg_deviation_weight: int = 8
    preference_violation_weight: int = 8
    reschedule_change_weight: int = 50
    first_hour_miss_weight: int = 5
    late_start_weight: int = 30
    max_institution_hours: int = 8
    split_course_penalty_weight: int = 40
    above_english_penalty_weight: int = 20
    same_hour_consistency_weight: int = 80
    same_room_consistency_weight: int = 60


SCENARIO_PRESETS: Dict[str, ScenarioWeights] = {
    "A": ScenarioWeights(
        name="A_estudiantes",
        student_gap_weight=25,
        teacher_gap_weight=5,
        excessive_daily_weight=15,
        consecutive_excess_weight=15,
        daily_balance_weight=45,
        daily_avg_deviation_weight=10,
        preference_violation_weight=4,
        same_hour_consistency_weight=100,
        same_room_consistency_weight=70,
    ),
    "B": ScenarioWeights(
        name="B_docentes",
        student_gap_weight=5,
        teacher_gap_weight=25,
        excessive_daily_weight=20,
        consecutive_excess_weight=10,
        daily_balance_weight=25,
        daily_avg_deviation_weight=6,
        preference_violation_weight=20,
        same_hour_consistency_weight=80,
        same_room_consistency_weight=60,
    ),
    "C": ScenarioWeights(
        name="C_equilibrio",
        student_gap_weight=15,
        teacher_gap_weight=15,
        excessive_daily_weight=15,
        consecutive_excess_weight=12,
        daily_balance_weight=35,
        daily_avg_deviation_weight=8,
        preference_violation_weight=12,
        same_hour_consistency_weight=80,
        same_room_consistency_weight=60,
    ),
}


@dataclass
class TimetableInstance:
    instance_id: str
    description: str
    timeslots: List[TimeSlot]
    teachers: Dict[str, Teacher]
    groups: Dict[str, Group]
    rooms: Dict[str, Room]
    courses: Dict[str, CourseSession]
    preferences: List[SoftPreference] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "instance_id": self.instance_id,
            "description": self.description,
            "timeslots": [asdict(t) for t in self.timeslots],
            "teachers": {k: asdict(v) for k, v in self.teachers.items()},
            "groups": {k: asdict(v) for k, v in self.groups.items()},
            "rooms": {k: asdict(v) for k, v in self.rooms.items()},
            "courses": {k: asdict(v) for k, v in self.courses.items()},
            "preferences": [asdict(p) for p in self.preferences],
            "metadata": self.metadata,
        }

    def to_json(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=2)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TimetableInstance":
        return cls(
            instance_id=data["instance_id"],
            description=data.get("description", ""),
            timeslots=[TimeSlot(**t) for t in data["timeslots"]],
            teachers={k: Teacher(**v) for k, v in data["teachers"].items()},
            groups={k: Group(**v) for k, v in data["groups"].items()},
            rooms={k: Room(**v) for k, v in data["rooms"].items()},
            courses={k: CourseSession(**v) for k, v in data["courses"].items()},
            preferences=[SoftPreference(**p) for p in data.get("preferences", [])],
            metadata=data.get("metadata", {}),
        )

    @classmethod
    def from_json(cls, path: str) -> "TimetableInstance":
        with open(path, "r", encoding="utf-8") as f:
            return cls.from_dict(json.load(f))


@dataclass
class Assignment:
    course_id: str
    session_idx: int
    slot_id: str
    room_id: str


@dataclass
class ScheduleSolution:
    instance_id: str
    solver_name: str
    scenario: str
    assignments: List[Assignment]
    solve_time_sec: float = 0.0
    status: str = "UNKNOWN"
    validation_report: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "instance_id": self.instance_id,
            "solver_name": self.solver_name,
            "scenario": self.scenario,
            "assignments": [asdict(a) for a in self.assignments],
            "solve_time_sec": self.solve_time_sec,
            "status": self.status,
            "validation_report": self.validation_report,
        }

    def to_json(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=2)

    @classmethod
    def from_json(cls, path: str) -> "ScheduleSolution":
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return cls(
            instance_id=data["instance_id"],
            solver_name=data["solver_name"],
            scenario=data.get("scenario", "C"),
            assignments=[Assignment(**a) for a in data["assignments"]],
            solve_time_sec=data.get("solve_time_sec", 0.0),
            status=data.get("status", "UNKNOWN"),
            validation_report=data.get("validation_report", {}),
        )
