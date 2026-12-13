"""Object-oriented domain classes matching the SE report's Class Diagram.
Shows Inheritance (Student/Organizer inherit from User; Table/Hall/Auditorium inherit from Resource)
and Polymorphism (each subclass has its own can_book() rule).
"""
from abc import ABC, abstractmethod
from datetime import datetime

from db import all_
from overlap import overlaps
from validation import HttpError


def _minutes_between(start_time, end_time):
    t1 = datetime.strptime(start_time, "%H:%M")
    t2 = datetime.strptime(end_time, "%H:%M")
    return int((t2 - t1).total_seconds() // 60)


# ---------- User Hierarchy (Inheritance + Polymorphism) ----------
class User(ABC):
    def __init__(self, id, name, email, role):
        self.id = id
        self.name = name
        self.email = email
        self.role = role

    @abstractmethod
    def can_book(self, resource):
        """Each user role decides which resources it is allowed to reserve."""

    @classmethod
    def from_row(cls, row):
        if row is None or isinstance(row, User):
            return row
        if row["role"] == "Student":
            return Student(row["id"], row.get("name", ""), row.get("email", ""))
        if row["role"] == "Organizer":
            return Organizer(row["id"], row.get("name", ""), row.get("email", ""))
        raise HttpError(400, f"Unknown role: {row['role']}")


class Student(User):
    def __init__(self, id, name, email):
        super().__init__(id, name, email, "Student")

    def can_book(self, resource):
        return resource.resource_type in ("Table", "Hall")


class Organizer(User):
    def __init__(self, id, name, email):
        super().__init__(id, name, email, "Organizer")

    def can_book(self, resource):
        return resource.resource_type in ("Hall", "Auditorium")


# ---------- Resource Hierarchy (Inheritance + Static Search) ----------
class Resource(ABC):
    resource_type = ""

    def __init__(self, id, name, capacity=None, location="", is_active=1, parent_id=None, parent_name=None):
        self.id = id
        self.name = name
        self.capacity = capacity
        self.location = location or ""
        self.is_active = is_active
        self.parent_id = parent_id
        self.parent_name = parent_name

    def check_availability(self, date, start=None, end=None):
        booked = all_(
            "SELECT start_time, end_time FROM Reservations "
            "WHERE resource_id=? AND date=? AND status='active' ORDER BY start_time",
            self.id, date,
        )
        if start and end:
            return not any(overlaps(start, end, b["start_time"], b["end_time"]) for b in booked)
        return booked

    @staticmethod
    def find_available_resources(date, start, end, resource_type=None):
        sql = """
            SELECT r.*, p.name AS parent_name
            FROM Resources r
            LEFT JOIN Resources p ON p.id = r.parent_id
            WHERE r.is_active = 1
              AND NOT EXISTS (
                SELECT 1 FROM Reservations res
                WHERE res.resource_id = r.id
                  AND res.date = ?
                  AND res.status = 'active'
                  AND res.start_time < ?
                  AND res.end_time > ?
              )
        """
        params = [date, end, start]
        if resource_type:
            sql += " AND r.type = ?"
            params.append(resource_type)
        sql += " ORDER BY r.type, r.id"
        return all_(sql, *params)

    @classmethod
    def from_row(cls, row):
        if row is None or isinstance(row, Resource):
            return row
        mapping = {"Table": Table, "Hall": Hall, "Auditorium": Auditorium}
        sub = mapping.get(row["type"])
        if not sub:
            raise HttpError(400, f"Unknown resource type: {row['type']}")
        return sub(
            id=row["id"],
            name=row["name"],
            capacity=row.get("capacity"),
            location=row.get("location", ""),
            is_active=row.get("is_active", 1),
            parent_id=row.get("parent_id"),
            parent_name=row.get("parent_name"),
        )


class Table(Resource):
    resource_type = "Table"


class Hall(Resource):
    resource_type = "Hall"


class Auditorium(Resource):
    resource_type = "Auditorium"


# ---------- Event, Reservation & BoothDesign (Derived Attributes) ----------
class Event:
    def __init__(self, **row):
        self.data = dict(row)

    @property
    def duration(self):
        return _minutes_between(self.data["start_time"], self.data["end_time"])

    def to_dict(self):
        return {**self.data, "duration": self.duration}


class Reservation:
    def __init__(self, **row):
        self.data = dict(row)

    @property
    def duration(self):
        return _minutes_between(self.data["start_time"], self.data["end_time"])

    def to_dict(self):
        return {**self.data, "duration": self.duration}


class BoothDesign:
    def __init__(self, **row):
        self.data = dict(row)

    @property
    def element_count(self):
        return len(self.data.get("elements") or [])

    def to_dict(self):
        return {**self.data, "element_count": self.element_count}
