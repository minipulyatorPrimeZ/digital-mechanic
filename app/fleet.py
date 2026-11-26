"""Парк: карточки ТС и история проверок из vehicles.json (Mock ML список машин не отдаёт)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache

from app.config import settings


@dataclass
class Vehicle:
    vehicle_id: str
    garage_no: str
    make: str
    model: str | None
    vehicle_type: str
    engine_model: str
    fuel: str
    sessions: list[dict] = field(default_factory=list)

    @property
    def title(self) -> str:
        return f"{self.make} {self.model}" if self.model else self.make

    def session(self, session_id: str) -> dict | None:
        return next((s for s in self.sessions if s["session_id"] == session_id), None)

    @property
    def latest(self) -> dict | None:
        return self.sessions[-1] if self.sessions else None

    def card(self) -> dict:
        return {"vehicle_id": self.vehicle_id, "garage_no": self.garage_no, "make": self.make, "model": self.model,
                "title": self.title, "vehicle_type": self.vehicle_type, "engine_model": self.engine_model,
                "fuel": self.fuel}


@lru_cache(maxsize=1)
def load_fleet() -> dict[str, Vehicle]:
    data = json.loads(settings.fleet_data_path.read_text(encoding="utf-8"))
    out = {}
    for v in data["vehicles"]:
        sessions = sorted(v["sessions"], key=lambda s: s["checked_at"])
        out[v["vehicle_id"]] = Vehicle(v["vehicle_id"], v["garage_no"], v["make"], v.get("model"), v["vehicle_type"],
                                       v["engine_model"], v["fuel"], sessions)
    return out


@lru_cache(maxsize=1)
def fault_types() -> dict[str, str]:
    return {f["code"]: f["title"] for f in json.loads(settings.fault_types_path.read_text(encoding="utf-8"))}


def get_vehicle(vehicle_id: str) -> Vehicle | None:
    return load_fleet().get(vehicle_id)


_LAT = str.maketrans("АВЕКМНОРСТУХ", "ABEKMHOPCTYX")


def normalize_plate(text: str) -> str:
    """Госномер в виде vehicle_id: кириллица → похожие латинские буквы, без пробелов, верхний регистр."""
    t = "".join(ch for ch in text.upper() if ch.isalnum())
    return t.translate(_LAT)


def find_vehicle(text: str) -> Vehicle | None:
    """Поиск ТС по госномеру или гаражному номеру (для выбора машины голосом/фото)."""
    q = normalize_plate(text)
    fleet = load_fleet()
    if q in fleet:
        return fleet[q]
    for v in fleet.values():
        if normalize_plate(v.garage_no) == q or q and q in v.vehicle_id:
            return v
    return None
