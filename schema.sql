-- Campus Event Planner database tables (SQLite).
-- Dates are 'YYYY-MM-DD' and times are 'HH:MM' so text sorting works naturally.

CREATE TABLE IF NOT EXISTS Users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  email TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('Student', 'Organizer')),
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS Resources (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE,
  type TEXT NOT NULL CHECK (type IN ('Table', 'Hall', 'Auditorium')),
  capacity INTEGER,
  location TEXT NOT NULL DEFAULT '',
  is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
  parent_id INTEGER REFERENCES Resources(id)  -- A Table belongs to an Auditorium or Hall
);

CREATE TABLE IF NOT EXISTS Events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  organizer_id INTEGER NOT NULL REFERENCES Users(id),
  title TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  event_date TEXT NOT NULL,
  start_time TEXT NOT NULL,
  end_time TEXT NOT NULL CHECK (end_time > start_time),
  resource_id INTEGER NOT NULL REFERENCES Resources(id),
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS Reservations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES Users(id),
  resource_id INTEGER NOT NULL REFERENCES Resources(id),
  event_id INTEGER REFERENCES Events(id) ON DELETE SET NULL,
  event_name TEXT NOT NULL DEFAULT '',
  date TEXT NOT NULL,
  start_time TEXT NOT NULL,
  end_time TEXT NOT NULL CHECK (end_time > start_time),
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'cancelled')),
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_res_slot ON Reservations(resource_id, date, status);

CREATE TABLE IF NOT EXISTS BoothDesigns (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES Users(id),
  reservation_id INTEGER REFERENCES Reservations(id) ON DELETE SET NULL,
  name TEXT NOT NULL,
  updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS DesignElements (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  design_id INTEGER NOT NULL REFERENCES BoothDesigns(id) ON DELETE CASCADE,
  type TEXT NOT NULL CHECK (type IN ('table', 'chair', 'poster', 'banner')),
  label TEXT NOT NULL DEFAULT '',
  x REAL NOT NULL,
  y REAL NOT NULL,
  w REAL NOT NULL,
  h REAL NOT NULL,
  color TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS Notifications (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES Users(id) ON DELETE CASCADE,
  message TEXT NOT NULL,
  type TEXT NOT NULL DEFAULT 'info' CHECK (type IN ('info', 'warning', 'cancelled')),
  is_read INTEGER NOT NULL DEFAULT 0 CHECK (is_read IN (0, 1)),
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Database safety rule: prevent overlapping active reservations even at the SQL level
CREATE TRIGGER IF NOT EXISTS trg_res_no_overlap_ins
BEFORE INSERT ON Reservations
WHEN NEW.status = 'active'
BEGIN
  SELECT RAISE(ABORT, 'Overlapping active reservation.')
  WHERE EXISTS (
    SELECT 1 FROM Reservations
    WHERE resource_id = NEW.resource_id
      AND date = NEW.date
      AND status = 'active'
      AND start_time < NEW.end_time
      AND end_time > NEW.start_time
  );
END;

CREATE TRIGGER IF NOT EXISTS trg_res_no_overlap_upd
BEFORE UPDATE OF resource_id, date, start_time, end_time, status ON Reservations
WHEN NEW.status = 'active'
BEGIN
  SELECT RAISE(ABORT, 'Overlapping active reservation.')
  WHERE EXISTS (
    SELECT 1 FROM Reservations
    WHERE resource_id = NEW.resource_id
      AND date = NEW.date
      AND status = 'active'
      AND id <> NEW.id
      AND start_time < NEW.end_time
      AND end_time > NEW.start_time
  );
END;
