import sqlite3
import json
import os
from typing import Dict, Any, List
from dotenv import load_dotenv

load_dotenv()

DB_PATH = "bot_database.db"

class DatabaseManager:
    def __init__(self):
        # Determine if we should use PostgreSQL (e.g. via env var)
        self.use_postgres = os.environ.get("USE_POSTGRES", "false").lower() == "true"
        self.pg_dsn = os.environ.get("DATABASE_URL", "")
        
        import socket
        if "instance" in socket.gethostname().lower():
            self.pg_dsn = self.pg_dsn.replace("34.34.50.3", "localhost")
            
        self._pg_conn = None
        self._store_cache = {}  # key -> (value, timestamp)
        self.init_db()

    def get_connection(self):
        if self.use_postgres:
            import psycopg2
            try:
                if self._pg_conn is None or self._pg_conn.closed != 0:
                    self._pg_conn = psycopg2.connect(self.pg_dsn, connect_timeout=5)
                return self._pg_conn
            except Exception:
                # Fallback to local SQLite if remote PostgreSQL is unreachable
                return sqlite3.connect(DB_PATH, isolation_level=None)
        else:
            return sqlite3.connect(DB_PATH, isolation_level=None)

    def init_db(self):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            if self.use_postgres:
                cursor.execute('''
                    CREATE TABLE IF NOT EXISTS store (
                        key TEXT PRIMARY KEY,
                        value TEXT
                    )
                ''')
                cursor.execute('''
                    CREATE TABLE IF NOT EXISTS trade_history (
                        id SERIAL PRIMARY KEY,
                        pos_id TEXT,
                        symbol TEXT,
                        side TEXT,
                        entry_price REAL,
                        exit_price REAL,
                        quantity REAL,
                        net_pnl REAL,
                        reason TEXT,
                        opened_at TEXT,
                        closed_at TEXT
                    )
                ''')
                cursor.execute('''
                    CREATE TABLE IF NOT EXISTS heartbeats (
                        node_id TEXT PRIMARY KEY,
                        last_seen DOUBLE PRECISION,
                        is_preferred_leader BOOLEAN
                    )
                ''')
            else:
                cursor.execute('''
                    CREATE TABLE IF NOT EXISTS store (
                        key TEXT PRIMARY KEY,
                        value TEXT
                    )
                ''')
                cursor.execute('''
                    CREATE TABLE IF NOT EXISTS trade_history (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        pos_id TEXT,
                        symbol TEXT,
                        side TEXT,
                        entry_price REAL,
                        exit_price REAL,
                        quantity REAL,
                        net_pnl REAL,
                        reason TEXT,
                        opened_at TEXT,
                        closed_at TEXT
                    )
                ''')
                cursor.execute('''
                    CREATE TABLE IF NOT EXISTS heartbeats (
                        node_id TEXT PRIMARY KEY,
                        last_seen REAL,
                        is_preferred_leader BOOLEAN
                    )
                ''')
            conn.commit()

    def update_heartbeat(self, node_id: str, last_seen: float, is_preferred: bool):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            if self.use_postgres:
                cursor.execute('''
                    INSERT INTO heartbeats (node_id, last_seen, is_preferred_leader) 
                    VALUES (%s, EXTRACT(EPOCH FROM NOW()), %s)
                    ON CONFLICT (node_id) DO UPDATE SET last_seen = EXTRACT(EPOCH FROM NOW()), is_preferred_leader = EXCLUDED.is_preferred_leader
                ''', (node_id, is_preferred))
            else:
                cursor.execute('''
                    INSERT INTO heartbeats (node_id, last_seen, is_preferred_leader) 
                    VALUES (?, ?, ?)
                    ON CONFLICT(node_id) DO UPDATE SET last_seen=excluded.last_seen, is_preferred_leader=excluded.is_preferred_leader
                ''', (node_id, last_seen, is_preferred))
            conn.commit()

    def delete_heartbeat(self, node_id: str):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            if self.use_postgres:
                cursor.execute('DELETE FROM heartbeats WHERE node_id = %s', (node_id,))
            else:
                cursor.execute('DELETE FROM heartbeats WHERE node_id = ?', (node_id,))
            conn.commit()

    def get_all_heartbeats(self) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            cursor = conn.cursor()
            if self.use_postgres:
                cursor.execute('SELECT node_id, last_seen, is_preferred_leader, EXTRACT(EPOCH FROM NOW()) FROM heartbeats')
                rows = cursor.fetchall()
                return [{'node_id': r[0], 'last_seen': r[1], 'is_preferred_leader': bool(r[2]), 'db_time': r[3]} for r in rows]
            else:
                import time
                cursor.execute('SELECT node_id, last_seen, is_preferred_leader FROM heartbeats')
                rows = cursor.fetchall()
                return [{'node_id': r[0], 'last_seen': r[1], 'is_preferred_leader': bool(r[2]), 'db_time': time.time()} for r in rows]

    def set_store(self, key: str, value: Dict[str, Any]):
        import time
        self._store_cache[key] = (value, time.time())
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                val_str = json.dumps(value)
                if self.use_postgres:
                    cursor.execute('''
                        INSERT INTO store (key, value) VALUES (%s, %s)
                        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
                    ''', (key, val_str))
                else:
                    cursor.execute('''
                        INSERT INTO store (key, value) VALUES (?, ?)
                        ON CONFLICT(key) DO UPDATE SET value=excluded.value
                    ''', (key, val_str))
                conn.commit()
        except Exception:
            pass

    def get_store(self, key: str) -> Dict[str, Any]:
        import time
        now = time.time()
        cached = self._store_cache.get(key)
        if cached and (now - cached[1]) < 3.0:
            return cached[0]
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                if self.use_postgres:
                    cursor.execute('SELECT value FROM store WHERE key = %s', (key,))
                else:
                    cursor.execute('SELECT value FROM store WHERE key = ?', (key,))
                row = cursor.fetchone()
                val = json.loads(row[0]) if row else {}
                self._store_cache[key] = (val, now)
                return val
        except Exception:
            if cached:
                return cached[0]
            return {}

    def get_store_strict(self, key: str):
        """get_store ile aynı, ama okuma HATASINDA istisna fırlatır ({} 'kayıt yok' ile karıştırılmasın)."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            if self.use_postgres:
                cursor.execute('SELECT value FROM store WHERE key = %s', (key,))
            else:
                cursor.execute('SELECT value FROM store WHERE key = ?', (key,))
            row = cursor.fetchone()
            return json.loads(row[0]) if row else {}

    def insert_trade_history(self, trade: Dict[str, Any]):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            args = (
                trade.get("pos_id"), trade.get("symbol"), trade.get("side"),
                trade.get("entry_price", 0), trade.get("exit_price", 0), trade.get("quantity", 0),
                trade.get("net_pnl", 0), trade.get("reason"), trade.get("opened_at"), trade.get("closed_at")
            )
            if self.use_postgres:
                cursor.execute('''
                    INSERT INTO trade_history (pos_id, symbol, side, entry_price, exit_price, quantity, net_pnl, reason, opened_at, closed_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ''', args)
            else:
                cursor.execute('''
                    INSERT INTO trade_history (pos_id, symbol, side, entry_price, exit_price, quantity, net_pnl, reason, opened_at, closed_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''', args)
            conn.commit()

    def get_all_trade_history(self) -> list:
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT * FROM trade_history ORDER BY id DESC LIMIT 100')
            rows = cursor.fetchall()
            history = []
            for row in rows:
                history.append({
                    "id": row[0],
                    "pos_id": row[1],
                    "symbol": row[2],
                    "side": row[3],
                    "entry_price": row[4],
                    "exit_price": row[5],
                    "quantity": row[6],
                    "net_pnl": row[7],
                    "reason": row[8],
                    "opened_at": row[9],
                    "closed_at": row[10]
                })
            return history

    def get_trade_history_full(self) -> list:
        """Sınırsız geçmiş (temizlik/denetim için). get_all_trade_history yalnız son 100 kaydı döner."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT * FROM trade_history ORDER BY id ASC')
            return [{"id": r[0], "pos_id": r[1], "symbol": r[2], "side": r[3], "entry_price": r[4], "exit_price": r[5],
                     "quantity": r[6], "net_pnl": r[7], "reason": r[8], "opened_at": r[9], "closed_at": r[10]}
                    for r in cursor.fetchall()]

    def delete_trade_history_ids(self, ids: list) -> int:
        ids = [int(i) for i in ids]
        if not ids:
            return 0
        with self.get_connection() as conn:
            cursor = conn.cursor()
            ph = "%s" if self.use_postgres else "?"
            for chunk in (ids[i:i + 200] for i in range(0, len(ids), 200)):
                cursor.execute(f"DELETE FROM trade_history WHERE id IN ({','.join([ph] * len(chunk))})", tuple(chunk))
            conn.commit()
        return len(ids)

    def delete_all(self):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('DELETE FROM store')
            cursor.execute('DELETE FROM trade_history')
            cursor.execute('DELETE FROM heartbeats')
            conn.commit()

db_manager = DatabaseManager()

def migrate_json_to_db():
    pass

migrate_json_to_db()
