"""Service layer: ALL business rules live here (routes stay thin, tests call this directly)."""
import re
import sqlite3
from datetime import datetime

from db import one, all_, run, transaction
from models import BoothDesign, Event, Reservation, Resource, User
from overlap import overlaps
from validation import HttpError, validate_slot, to_int


class ReservationService:
    """Encapsulates reservation, event, resource, notification, and booth-design business rules."""

    # ---------- helpers ----------
    @staticmethod
    def get_resource(rid):
        return one(
            "SELECT r.*, p.name AS parent_name FROM Resources r "
            "LEFT JOIN Resources p ON p.id=r.parent_id WHERE r.id=?",
            rid,
        )

    @staticmethod
    def find_conflict(rid, date, start, end, ignore_id=-1):
        """Same rule as overlap.py, expressed in SQL: existing.start < new.end AND existing.end > new.start."""
        c = one(
            """SELECT * FROM Reservations WHERE resource_id=? AND date=? AND status='active'
               AND id<>? AND start_time<? AND end_time>?""",
            rid, date, ignore_id, end, start,
        )
        if c and overlaps(c["start_time"], c["end_time"], start, end):
            return c
        return None

    @staticmethod
    def assert_can_book(user, res):
        u_obj = User.from_row(user)
        r_obj = Resource.from_row(res)
        if not u_obj.can_book(r_obj):
            raise HttpError(403, f"{user['role']}s cannot reserve a {res['type']}.")

    @staticmethod
    def conflict_error(res, c):
        return HttpError(
            409,
            f"{res['name']} is already booked {c['start_time']}-{c['end_time']} on {c['date']}. "
            "Choose another time or location.",
            conflict={"start": c["start_time"], "end": c["end_time"]},
        )

    @staticmethod
    def slot_of(b):
        return to_int(b.get("resource_id"), "Choose a location."), b.get("date"), b.get("start"), b.get("end")

    # ---------- notifications (FR-12) ----------
    @staticmethod
    def create_notification(user_id, message, ntype="info"):
        if ntype not in ("info", "warning", "cancelled"):
            ntype = "info"
        return run(
            "INSERT INTO Notifications(user_id, message, type) VALUES(?,?,?)",
            user_id, message, ntype,
        ).lastrowid

    @staticmethod
    def list_notifications(user):
        items = all_(
            "SELECT id, user_id, message, type, is_read, created_at "
            "FROM Notifications WHERE user_id=? ORDER BY id DESC LIMIT 100",
            user["id"],
        )
        unread = sum(1 for n in items if not n["is_read"])
        return {"items": items, "unread_count": unread}

    @staticmethod
    @transaction
    def mark_notification_read(user, nid):
        if not one("SELECT 1 AS x FROM Notifications WHERE id=? AND user_id=?", nid, user["id"]):
            raise HttpError(404, "Notification not found.")
        run("UPDATE Notifications SET is_read=1 WHERE id=? AND user_id=?", nid, user["id"])
        return {"ok": True}

    @staticmethod
    @transaction
    def mark_all_notifications_read(user):
        run("UPDATE Notifications SET is_read=1 WHERE user_id=? AND is_read=0", user["id"])
        return {"ok": True}

    # ---------- resources (FR-4, FR-11) ----------
    @staticmethod
    def list_resources(include_inactive=False):
        where = "" if include_inactive else "WHERE r.is_active=1 "
        return all_(
            f"SELECT r.*, p.name AS parent_name FROM Resources r "
            f"LEFT JOIN Resources p ON p.id=r.parent_id {where}ORDER BY r.type, r.id"
        )

    @staticmethod
    def find_available_resources(date, start, end, resource_type=None):
        validate_slot(date, start, end)
        if resource_type and resource_type not in ("Table", "Hall", "Auditorium"):
            raise HttpError(400, "Invalid resource type.")
        return Resource.find_available_resources(date, start, end, resource_type)

    @staticmethod
    def _has_future_active_reservations(rid):
        return one(
            """SELECT 1 AS x FROM Reservations
               WHERE resource_id=? AND status='active'
                 AND (date > date('now','localtime')
                      OR (date = date('now','localtime') AND end_time > time('now','localtime')))""",
            rid,
        ) is not None

    @staticmethod
    def _clean_resource_payload(b, existing=None):
        name = str(b.get("name") if "name" in b else (existing["name"] if existing else "")).strip()
        if not 2 <= len(name) <= 80:
            raise HttpError(400, "Resource name must be 2-80 characters.")
        rtype = b.get("type") if "type" in b else (existing["type"] if existing else None)
        if rtype not in ("Table", "Hall", "Auditorium"):
            raise HttpError(400, "Resource type must be Table, Hall, or Auditorium.")
        location = str(b.get("location") if "location" in b else (existing["location"] if existing else "")).strip()
        if len(location) > 120:
            raise HttpError(400, "Location must be at most 120 characters.")
        cap_raw = b.get("capacity") if "capacity" in b else (existing["capacity"] if existing else None)
        capacity = None
        if cap_raw is not None and str(cap_raw).strip() != "":
            capacity = to_int(cap_raw, "Capacity must be a positive integer.")
            if capacity < 1 or capacity > 10000:
                raise HttpError(400, "Capacity must be between 1 and 10000.")
        pid_raw = b.get("parent_id") if "parent_id" in b else (existing["parent_id"] if existing else None)
        parent_id = None
        if pid_raw is not None and str(pid_raw).strip() != "":
            parent_id = to_int(pid_raw, "Invalid parent resource.")
            parent = ReservationService.get_resource(parent_id)
            if not parent or parent["type"] not in ("Auditorium", "Hall"):
                raise HttpError(400, "Parent venue must be an existing Hall or Auditorium.")
            if existing and parent_id == existing["id"]:
                raise HttpError(400, "A resource cannot be its own parent.")
        if rtype == "Table" and not parent_id:
            raise HttpError(400, "A Table must belong to a parent Hall or Auditorium.")
        is_active = existing["is_active"] if existing else 1
        if "is_active" in b:
            is_active = 1 if b["is_active"] else 0
        return name, rtype, capacity, location, parent_id, is_active

    @staticmethod
    @transaction
    def create_resource(user, b):
        if user["role"] != "Organizer":
            raise HttpError(403, "Only Organizers can manage resources.")
        name, rtype, capacity, location, parent_id, is_active = ReservationService._clean_resource_payload(b)
        try:
            rid = run(
                "INSERT INTO Resources(name,type,capacity,location,parent_id,is_active) VALUES(?,?,?,?,?,?)",
                name, rtype, capacity, location, parent_id, is_active,
            ).lastrowid
        except sqlite3.IntegrityError:
            raise HttpError(409, "A resource with that name already exists.")
        return ReservationService.get_resource(rid)

    @staticmethod
    @transaction
    def update_resource(user, rid, b):
        if user["role"] != "Organizer":
            raise HttpError(403, "Only Organizers can manage resources.")
        existing = ReservationService.get_resource(rid)
        if not existing:
            raise HttpError(404, "Resource not found.")
        name, rtype, capacity, location, parent_id, is_active = ReservationService._clean_resource_payload(b, existing)
        moving_or_deactivating = (
            is_active == 0
            or rtype != existing["type"]
            or parent_id != existing["parent_id"]
            or location != (existing["location"] or "")
        )
        if moving_or_deactivating and ReservationService._has_future_active_reservations(rid):
            raise HttpError(
                409,
                "Cannot deactivate, move, or change the type/location of a resource with future active reservations.",
            )
        try:
            run(
                "UPDATE Resources SET name=?, type=?, capacity=?, location=?, parent_id=?, is_active=? WHERE id=?",
                name, rtype, capacity, location, parent_id, is_active, rid,
            )
        except sqlite3.IntegrityError:
            raise HttpError(409, "A resource with that name already exists.")
        return ReservationService.get_resource(rid)

    @staticmethod
    @transaction
    def set_table_count(user, parent_id, target_count, location="", capacity=4):
        """Allow organizers to scale the number of active tables in a parent venue."""
        if user["role"] != "Organizer":
            raise HttpError(403, "Only Organizers can manage resources.")
        parent_id = to_int(parent_id, "Invalid parent venue.")
        parent = ReservationService.get_resource(parent_id)
        if not parent or parent["type"] not in ("Auditorium", "Hall"):
            raise HttpError(404, "Parent venue not found.")
        count = to_int(target_count, "Target table count must be a non-negative integer.")
        if count < 0 or count > 200:
            raise HttpError(400, "Table count must be between 0 and 200.")

        tables = all_(
            "SELECT * FROM Resources WHERE type='Table' AND parent_id=? ORDER BY id",
            parent_id,
        )
        active_tables = [t for t in tables if t["is_active"]]
        inactive_tables = [t for t in tables if not t["is_active"]]

        if count > len(active_tables):
            needed = count - len(active_tables)
            for t in inactive_tables:
                if needed <= 0:
                    break
                run("UPDATE Resources SET is_active=1 WHERE id=?", t["id"])
                needed -= 1
            idx = len(tables) + 1
            while needed > 0:
                tname = f"Table {idx}"
                while one("SELECT 1 AS x FROM Resources WHERE name=?", tname):
                    idx += 1
                    tname = f"Table {idx}"
                loc = location.strip() if location else f"{parent['name']} - Table {idx}"
                run(
                    "INSERT INTO Resources(name,type,capacity,location,parent_id,is_active) VALUES(?,?,?,?,?,1)",
                    tname, "Table", capacity, loc, parent_id,
                )
                idx += 1
                needed -= 1
        elif count < len(active_tables):
            to_disable = len(active_tables) - count
            for t in reversed(active_tables):
                if to_disable <= 0:
                    break
                if ReservationService._has_future_active_reservations(t["id"]):
                    raise HttpError(
                        409,
                        f"Cannot reduce table count: {t['name']} has future active reservations.",
                    )
                run("UPDATE Resources SET is_active=0 WHERE id=?", t["id"])
                to_disable -= 1
        return ReservationService.list_resources(include_inactive=True)

    # ---------- reservations ----------
    @staticmethod
    @transaction
    def create_reservation(user, b, event_id=None):
        rid, date, start, end = ReservationService.slot_of(b)
        res = ReservationService.get_resource(rid)
        if not res:
            raise HttpError(404, "Resource not found.")
        if not res.get("is_active", 1):
            raise HttpError(400, "This resource is currently inactive.")
        ReservationService.assert_can_book(user, res)

        raw_eid = event_id if event_id is not None else b.get("event_id")
        linked_eid = None
        event_name = ""
        if raw_eid is not None and str(raw_eid).strip() != "":
            linked_eid = to_int(raw_eid, "Invalid event.")
            ev = ReservationService.get_event(linked_eid)
            if not ev:
                raise HttpError(404, "Event not found.")
            # BR-3: Enforce event-resource hierarchy
            if res["type"] == "Table" and ev["resource_id"] != res["parent_id"]:
                raise HttpError(
                    400,
                    f"{res['name']} is not located in {ev['resource_name']} where '{ev['title']}' is hosted.",
                )
            if res["type"] == "Hall" and ev["resource_id"] != res["id"]:
                raise HttpError(
                    400,
                    f"{res['name']} does not match the event venue ({ev['resource_name']}).",
                )
            date = date or ev["event_date"]
            start = start or ev["start_time"]
            end = end or ev["end_time"]
            if date != ev["event_date"] or start < ev["start_time"] or end > ev["end_time"]:
                raise HttpError(
                    400,
                    f"Reservation must be within the event window ({ev['event_date']} {ev['start_time']}-{ev['end_time']}).",
                )
        elif user["role"] == "Student":
            if res["type"] == "Hall":
                event_name = str(b.get("event_name") or "").strip()
                if not 3 <= len(event_name) <= 100:
                    raise HttpError(400, "Please enter an event name (3-100 characters) for your hall reservation.")
            else:
                raise HttpError(400, "Please select an event for your table reservation.")

        validate_slot(date, start, end)
        c = ReservationService.find_conflict(rid, date, start, end)
        if c:
            raise ReservationService.conflict_error(res, c)
        try:
            return run(
                "INSERT INTO Reservations(user_id,resource_id,event_id,event_name,date,start_time,end_time) VALUES(?,?,?,?,?,?,?)",
                user["id"], rid, linked_eid, event_name, date, start, end,
            ).lastrowid
        except sqlite3.IntegrityError as exc:
            if "Overlapping active reservation" in str(exc):
                c2 = ReservationService.find_conflict(rid, date, start, end)
                if c2:
                    raise ReservationService.conflict_error(res, c2)
            raise

    @staticmethod
    def list_reservations(user):
        rows = all_(
            """SELECT r.*, res.name AS resource_name, res.type AS resource_type, res.location AS resource_location,
                      p.name AS parent_name, COALESCE(ev.title, NULLIF(r.event_name, '')) AS event_title
               FROM Reservations r
               JOIN Resources res ON res.id=r.resource_id
               LEFT JOIN Resources p ON p.id=res.parent_id
               LEFT JOIN Events ev ON ev.id=r.event_id
               WHERE r.user_id=? ORDER BY r.date DESC, r.start_time""",
            user["id"],
        )
        return [Reservation(**row).to_dict() for row in rows]

    @staticmethod
    def list_reservations_for_organizer(user):
        if user["role"] != "Organizer":
            raise HttpError(403, "Only Organizers can view student bookings.")
        rows = all_(
            """SELECT r.*, res.name AS resource_name, res.type AS resource_type, res.location AS resource_location,
                      p.name AS parent_name, ev.title AS event_title,
                      u.name AS student_name, u.email AS student_email
               FROM Reservations r
               JOIN Events ev ON ev.id=r.event_id
               JOIN Resources res ON res.id=r.resource_id
               LEFT JOIN Resources p ON p.id=res.parent_id
               JOIN Users u ON u.id=r.user_id
               WHERE ev.organizer_id=? AND r.user_id<>ev.organizer_id
               ORDER BY r.date DESC, r.start_time""",
            user["id"],
        )
        return [Reservation(**row).to_dict() for row in rows]

    @staticmethod
    @transaction
    def cancel_reservation(user, rid):
        r = one("SELECT * FROM Reservations WHERE id=? AND user_id=?", rid, user["id"])
        if not r:
            raise HttpError(404, "Reservation not found.")
        if r["status"] != "active":
            raise HttpError(400, "Reservation is already cancelled.")
        res = ReservationService.get_resource(r["resource_id"])
        if r["event_id"] and res and res["type"] != "Table" and one(
            "SELECT 1 AS x FROM Events WHERE id=? AND organizer_id=?", r["event_id"], user["id"]
        ):
            raise HttpError(400, "This reservation belongs to your event. Delete the event instead.")
        if datetime.strptime(f"{r['date']} {r['start_time']}", "%Y-%m-%d %H:%M") <= datetime.now():
            raise HttpError(400, "Cannot cancel a reservation that has already started.")
        run("UPDATE Reservations SET status='cancelled' WHERE id=?", rid)
        return {"ok": True}

    @staticmethod
    @transaction
    def organizer_cancel_reservation(user, rid):
        if user["role"] != "Organizer":
            raise HttpError(403, "Only Organizers can manage student bookings.")
        r = one(
            """SELECT r.*, ev.organizer_id, ev.title AS event_title, res.name AS resource_name
               FROM Reservations r
               JOIN Events ev ON ev.id=r.event_id
               JOIN Resources res ON res.id=r.resource_id
               WHERE r.id=? AND ev.organizer_id=? AND r.user_id<>ev.organizer_id""",
            rid, user["id"],
        )
        if not r:
            raise HttpError(404, "Student reservation not found for your events.")
        if r["status"] != "active":
            raise HttpError(400, "Reservation is already cancelled.")
        if datetime.strptime(f"{r['date']} {r['start_time']}", "%Y-%m-%d %H:%M") <= datetime.now():
            raise HttpError(400, "Cannot cancel a reservation that has already started.")
        run("UPDATE Reservations SET status='cancelled' WHERE id=?", rid)
        ReservationService.create_notification(
            r["user_id"],
            f"Your reservation for {r['resource_name']} ({r['date']} {r['start_time']}-{r['end_time']}) "
            f"for event '{r['event_title']}' was cancelled by the organizer.",
            "cancelled",
        )
        return {"ok": True}

    @staticmethod
    def availability(rid, date):
        res = ReservationService.get_resource(rid)
        if not res:
            raise HttpError(404, "Resource not found.")
        return Resource.from_row(res).check_availability(date)

    # ---------- events ----------
    EV_SQL = """SELECT e.*, r.name AS resource_name, r.type AS resource_type, r.location AS resource_location,
                       u.name AS organizer_name
                FROM Events e JOIN Resources r ON r.id=e.resource_id JOIN Users u ON u.id=e.organizer_id"""

    @staticmethod
    def get_event(eid):
        row = one(ReservationService.EV_SQL + " WHERE e.id=?", eid)
        return Event(**row).to_dict() if row else None

    @staticmethod
    def list_upcoming():
        rows = all_(
            ReservationService.EV_SQL + """ WHERE (e.event_date>date('now','localtime') OR
                (e.event_date=date('now','localtime') AND e.end_time>time('now','localtime')))
                ORDER BY e.event_date, e.start_time"""
        )
        return [Event(**row).to_dict() for row in rows]

    @staticmethod
    def list_my_events(user):
        rows = all_(
            ReservationService.EV_SQL + " WHERE e.organizer_id=? ORDER BY e.event_date DESC, e.start_time",
            user["id"],
        )
        return [Event(**row).to_dict() for row in rows]

    @staticmethod
    def clean_event(b):
        title, desc = str(b.get("title") or "").strip(), str(b.get("description") or "").strip()
        if not 3 <= len(title) <= 100:
            raise HttpError(400, "Title must be 3-100 characters.")
        if len(desc) > 1000:
            raise HttpError(400, "Description must be at most 1000 characters.")
        return title, desc

    @staticmethod
    @transaction
    def create_event(user, b):
        title, desc = ReservationService.clean_event(b)
        rid, date, start, end = ReservationService.slot_of(b)
        resv_id = ReservationService.create_reservation(user, b)
        eid = run(
            "INSERT INTO Events(organizer_id,title,description,event_date,start_time,end_time,resource_id) "
            "VALUES(?,?,?,?,?,?,?)",
            user["id"], title, desc, date, start, end, rid,
        ).lastrowid
        run("UPDATE Reservations SET event_id=? WHERE id=?", eid, resv_id)
        return ReservationService.get_event(eid)

    @staticmethod
    @transaction
    def update_event(user, eid, b):
        if not one("SELECT 1 AS x FROM Events WHERE id=? AND organizer_id=?", eid, user["id"]):
            raise HttpError(404, "Event not found.")
        title, desc = ReservationService.clean_event(b)
        rid, date, start, end = ReservationService.slot_of(b)
        validate_slot(date, start, end)
        res = ReservationService.get_resource(rid)
        if not res:
            raise HttpError(404, "Resource not found.")
        if not res.get("is_active", 1):
            raise HttpError(400, "This resource is currently inactive.")
        ReservationService.assert_can_book(user, res)
        rv = one(
            "SELECT r.id FROM Reservations r JOIN Events e ON e.id=r.event_id "
            "WHERE r.event_id=? AND r.user_id=e.organizer_id AND r.status='active'",
            eid,
        )
        c = ReservationService.find_conflict(rid, date, start, end, rv["id"] if rv else -1)
        if c:
            raise ReservationService.conflict_error(res, c)

        run(
            "UPDATE Events SET title=?,description=?,event_date=?,start_time=?,end_time=?,resource_id=? WHERE id=?",
            title, desc, date, start, end, rid, eid,
        )
        if rv:
            run(
                "UPDATE Reservations SET resource_id=?,date=?,start_time=?,end_time=? WHERE id=?",
                rid, date, start, end, rv["id"],
            )

        # NFR-4 + FR-12: Reconcile dependent student reservations against the updated event window & venue.
        dependents = all_(
            """SELECT r.*, res.name AS resource_name, res.type AS resource_type, res.parent_id
               FROM Reservations r
               JOIN Resources res ON res.id=r.resource_id
               WHERE r.event_id=? AND r.user_id<>? AND r.status='active'""",
            eid, user["id"],
        )
        for dep in dependents:
            out_of_window = dep["date"] != date or dep["start_time"] < start or dep["end_time"] > end
            wrong_venue = (
                (dep["resource_type"] == "Table" and dep["parent_id"] != rid)
                or (dep["resource_type"] == "Hall" and dep["resource_id"] != rid)
            )
            if out_of_window or wrong_venue:
                run("UPDATE Reservations SET status='cancelled' WHERE id=?", dep["id"])
                ReservationService.create_notification(
                    dep["user_id"],
                    f"Your reservation for {dep['resource_name']} ({dep['date']} {dep['start_time']}-{dep['end_time']}) "
                    f"was cancelled because event '{title}' changed to {date} {start}-{end} at {res['name']}.",
                    "cancelled",
                )
            else:
                ReservationService.create_notification(
                    dep["user_id"],
                    f"Event '{title}' was updated ({date} {start}-{end} at {res['name']}).",
                    "info",
                )

        return ReservationService.get_event(eid)

    @staticmethod
    @transaction
    def delete_event(user, eid):
        ev = one("SELECT * FROM Events WHERE id=? AND organizer_id=?", eid, user["id"])
        if not ev:
            raise HttpError(404, "Event not found.")
        affected = all_(
            """SELECT r.user_id, r.date, r.start_time, r.end_time, res.name AS resource_name
               FROM Reservations r
               JOIN Resources res ON res.id=r.resource_id
               WHERE r.event_id=? AND r.user_id<>? AND r.status='active'""",
            eid, user["id"],
        )
        for dep in affected:
            ReservationService.create_notification(
                dep["user_id"],
                f"Event '{ev['title']}' was cancelled by the organizer; your reservation for "
                f"{dep['resource_name']} ({dep['date']} {dep['start_time']}-{dep['end_time']}) has been cancelled.",
                "cancelled",
            )
        run("UPDATE Reservations SET status='cancelled' WHERE event_id=?", eid)
        run("DELETE FROM Events WHERE id=?", eid)
        return {"ok": True}

    # ---------- booth designs ----------
    TYPES = ("table", "chair", "poster", "banner")
    W, H = 800, 500

    @staticmethod
    def clean_design(user, b):
        name = str(b.get("name") or "").strip()
        if not name or len(name) > 60:
            raise HttpError(400, "Design name is required (max 60 characters).")
        rid = to_int(b["reservation_id"], "Bad reservation.") if b.get("reservation_id") else None
        if rid and not one("SELECT 1 AS x FROM Reservations WHERE id=? AND user_id=? AND status='active'", rid, user["id"]):
            raise HttpError(400, "Linked reservation is invalid or not yours.")
        els = b.get("elements")
        if not isinstance(els, list) or len(els) > 200:
            raise HttpError(400, "A design can have at most 200 elements.")
        clean = []
        for e in els:
            if not isinstance(e, dict) or e.get("type") not in ReservationService.TYPES:
                raise HttpError(400, "Unknown element type.")
            try:
                x, y, w, h = (float(e[k]) for k in ("x", "y", "w", "h"))
            except (KeyError, TypeError, ValueError):
                raise HttpError(400, "Element position/size must be numbers.")
            if w < 10 or h < 10 or x < 0 or y < 0 or x + w > ReservationService.W + 1 or y + h > ReservationService.H + 1:
                raise HttpError(400, "An element is outside the canvas or too small.")
            if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(e.get("color") or "")):
                raise HttpError(400, "Invalid element color.")
            clean.append((e["type"], str(e.get("label") or "")[:40], x, y, w, h, e["color"]))
        return name, rid, clean

    @staticmethod
    @transaction
    def save_design(user, did, b):
        name, rid, els = ReservationService.clean_design(user, b)
        if did:
            if not one("SELECT 1 AS x FROM BoothDesigns WHERE id=? AND user_id=?", did, user["id"]):
                raise HttpError(404, "Design not found.")
            run("UPDATE BoothDesigns SET name=?,reservation_id=?,updated_at=datetime('now') WHERE id=?", name, rid, did)
            run("DELETE FROM DesignElements WHERE design_id=?", did)
        else:
            did = run("INSERT INTO BoothDesigns(user_id,reservation_id,name) VALUES(?,?,?)", user["id"], rid, name).lastrowid
        for e in els:
            run("INSERT INTO DesignElements(design_id,type,label,x,y,w,h,color) VALUES(?,?,?,?,?,?,?,?)", did, *e)
        return ReservationService.get_design(user, did)

    @staticmethod
    def get_design(user, did):
        d = one("SELECT * FROM BoothDesigns WHERE id=? AND user_id=?", did, user["id"])
        if not d:
            raise HttpError(404, "Design not found.")
        els = all_("SELECT type,label,x,y,w,h,color FROM DesignElements WHERE design_id=? ORDER BY id", did)
        return BoothDesign(
            id=d["id"],
            user_id=d["user_id"],
            reservation_id=d["reservation_id"],
            name=d["name"],
            updated_at=d["updated_at"],
            elements=els,
        ).to_dict()

    @staticmethod
    def list_designs(user):
        return all_(
            """SELECT b.id, b.name, b.reservation_id, b.updated_at, COUNT(de.id) AS element_count
               FROM BoothDesigns b
               LEFT JOIN DesignElements de ON de.design_id = b.id
               WHERE b.user_id=?
               GROUP BY b.id
               ORDER BY b.updated_at DESC""",
            user["id"],
        )

    @staticmethod
    @transaction
    def delete_design(user, did):
        if not run("DELETE FROM BoothDesigns WHERE id=? AND user_id=?", did, user["id"]).rowcount:
            raise HttpError(404, "Design not found.")
        return {"ok": True}


# Module-level function aliases (preserve backwards compatibility with existing callers and tests)
TYPES = ReservationService.TYPES
W = ReservationService.W
H = ReservationService.H
EV_SQL = ReservationService.EV_SQL

get_resource = ReservationService.get_resource
find_conflict = ReservationService.find_conflict
assert_can_book = ReservationService.assert_can_book
conflict_error = ReservationService.conflict_error
slot_of = ReservationService.slot_of
create_notification = ReservationService.create_notification
list_notifications = ReservationService.list_notifications
mark_notification_read = ReservationService.mark_notification_read
mark_all_notifications_read = ReservationService.mark_all_notifications_read
list_resources = ReservationService.list_resources
find_available_resources = ReservationService.find_available_resources
create_resource = ReservationService.create_resource
update_resource = ReservationService.update_resource
set_table_count = ReservationService.set_table_count
create_reservation = ReservationService.create_reservation
list_reservations = ReservationService.list_reservations
list_reservations_for_organizer = ReservationService.list_reservations_for_organizer
cancel_reservation = ReservationService.cancel_reservation
organizer_cancel_reservation = ReservationService.organizer_cancel_reservation
availability = ReservationService.availability
get_event = ReservationService.get_event
list_upcoming = ReservationService.list_upcoming
list_my_events = ReservationService.list_my_events
clean_event = ReservationService.clean_event
create_event = ReservationService.create_event
update_event = ReservationService.update_event
delete_event = ReservationService.delete_event
clean_design = ReservationService.clean_design
save_design = ReservationService.save_design
get_design = ReservationService.get_design
list_designs = ReservationService.list_designs
delete_design = ReservationService.delete_design
