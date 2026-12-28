import json
from pathlib import Path
import sqlite3
import uuid

from .paths import game_data_path, game_prefix_path


SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS games (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    external_id TEXT,
    name TEXT NOT NULL,
    install_path TEXT NOT NULL,
    executable TEXT,
    prefix_path TEXT,
    launch_args TEXT NOT NULL DEFAULT '[]',
    runner TEXT NOT NULL DEFAULT 'auto',
    gamemode INTEGER NOT NULL DEFAULT 0,
    mangohud INTEGER NOT NULL DEFAULT 0,
    gamescope INTEGER NOT NULL DEFAULT 0,
    UNIQUE(source, external_id)
);
CREATE TABLE IF NOT EXISTS activity (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    kind TEXT NOT NULL,
    subject TEXT NOT NULL,
    status TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);
"""


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path)
        self.connection.row_factory = sqlite3.Row
        self.connection.executescript(SCHEMA)
        columns = {row[1] for row in self.connection.execute("PRAGMA table_info(games)")}
        if "runner" not in columns:
            self.connection.execute("ALTER TABLE games ADD COLUMN runner TEXT NOT NULL DEFAULT 'auto'")
        for column in ("gamemode", "mangohud", "gamescope"):
            if column not in columns:
                self.connection.execute(
                    f"ALTER TABLE games ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0"
                )
        self.connection.commit()

    def close(self):
        self.connection.close()

    def games(self):
        return [dict(row) for row in self.connection.execute(
            "SELECT * FROM games ORDER BY name COLLATE NOCASE"
        )]

    def upsert_discovered(self, game):
        game_id = game.get("id") or str(uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"linxira:{game['source']}:{game['external_id']}",
        ))
        game_data_path(game_id)
        self.connection.execute(
            """
            INSERT INTO games(id, source, external_id, name, install_path, executable, prefix_path, launch_args, runner)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source, external_id) DO UPDATE SET
                name=excluded.name,
                install_path=excluded.install_path,
                executable=COALESCE(excluded.executable, games.executable),
                prefix_path=COALESCE(excluded.prefix_path, games.prefix_path),
                runner=CASE WHEN excluded.runner = 'auto' THEN games.runner ELSE excluded.runner END
            """,
            (
                game_id,
                game["source"],
                game["external_id"],
                game["name"],
                game["install_path"],
                game.get("executable"),
                game.get("prefix_path"),
                json.dumps(game.get("launch_args", [])),
                game.get("runner", "auto"),
            ),
        )
        self.connection.commit()
        row = self.connection.execute(
            "SELECT id FROM games WHERE source = ? AND external_id = ?",
            (game["source"], game["external_id"]),
        ).fetchone()
        return row["id"]

    def add_imported(self, name, executable, runner="umu"):
        executable_path = Path(executable).resolve()
        if not executable_path.is_file() or executable_path.suffix.lower() != ".exe":
            raise ValueError("Imported Windows games must be regular .exe files")
        if runner not in {"umu", "wine"}:
            raise ValueError("Unsupported compatibility runner")
        game_id = self.upsert_discovered({
            "id": str(uuid.uuid4()),
            "source": "imported",
            "external_id": str(executable_path),
            "name": name,
            "install_path": str(executable_path.parent),
            "executable": str(executable_path),
            "runner": runner,
        })
        prefix = str(game_prefix_path(game_id))
        self.connection.execute(
            "UPDATE games SET prefix_path = ?, runner = ? WHERE id = ?",
            (prefix, runner, game_id),
        )
        self.connection.commit()
        return game_id

    def launch_options(self, game_id):
        row = self.connection.execute(
            "SELECT launch_args, runner, gamemode, mangohud, gamescope FROM games WHERE id = ?",
            (game_id,),
        ).fetchone()
        if row is None:
            raise ValueError("Unknown game ID")
        return dict(row)

    def update_launch_options(
        self, game_id, *, launch_args=None, gamemode=None, mangohud=None, gamescope=None
    ):
        if self.connection.execute("SELECT 1 FROM games WHERE id = ?", (game_id,)).fetchone() is None:
            raise ValueError("Unknown game ID")
        updates = {}
        if launch_args is not None:
            if not isinstance(launch_args, list) or len(launch_args) > 64:
                raise ValueError("Invalid launch arguments")
            for argument in launch_args:
                if (
                    not isinstance(argument, str)
                    or len(argument) > 4096
                    or "\x00" in argument
                ):
                    raise ValueError("Invalid launch arguments")
            updates["launch_args"] = json.dumps(launch_args, ensure_ascii=False)
        for key, value in (
            ("gamemode", gamemode),
            ("mangohud", mangohud),
            ("gamescope", gamescope),
        ):
            if value is None:
                continue
            if not isinstance(value, bool):
                raise ValueError(f"Invalid launch option: {key}")
            updates[key] = int(value)
        if updates:
            assignments = ", ".join(f"{column} = ?" for column in updates)
            self.connection.execute(
                f"UPDATE games SET {assignments} WHERE id = ?",
                (*updates.values(), game_id),
            )
            self.connection.commit()
        return self.launch_options(game_id)

    def record(self, kind, subject, status, detail=""):
        self.connection.execute(
            "INSERT INTO activity(kind, subject, status, detail) VALUES (?, ?, ?, ?)",
            (kind, subject, status, detail),
        )
        self.connection.commit()

    def activity(self, limit=100):
        return [dict(row) for row in self.connection.execute(
            "SELECT * FROM activity ORDER BY id DESC LIMIT ?", (limit,)
        )]
