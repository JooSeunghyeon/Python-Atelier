"""sqlite3 외래키·연결 수명·DEFERRED vs BEGIN IMMEDIATE 설계 비교를 제공한다.

3가지 설계:
1) NaiveSqliteStore: 기본 connect + with conn + DEFERRED, foreign_keys 미설정
2) ForeignKeyClosingStore: PRAGMA foreign_keys=ON + closing, 여전히 DEFERRED
3) StrictImmediateSqliteStore: foreign_keys + busy_timeout + WAL + closing
   + isolation_level=None + BEGIN IMMEDIATE
"""

from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Generator, Iterator, List, Optional, Sequence, Union

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    balance INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS transfers (
    id INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    amount INTEGER NOT NULL
);
"""

DbPath = Union[str, Path]


@dataclass(frozen=True)
class ContentionResult:
    """동시 read-then-write 경합 결과를 담는다."""

    errors: List[str]
    final_balance: int
    elapsed_seconds: float
    success_count: int
    error_count: int


@dataclass
class _WorkerState:
    """스레드 워커가 공유하는 가변 상태를 담는다."""

    errors: List[str] = field(default_factory=list)
    successes: List[int] = field(default_factory=list)


def _normalize_db_path(db_path: DbPath) -> str:
    """경로를 연결 문자열로 정규화한다."""
    return str(db_path)


def _is_memory_path(db_path: str) -> bool:
    """인메모리 DB 경로인지 판별한다."""
    lowered = db_path.lower()
    return lowered == ":memory:" or "mode=memory" in lowered


def _execute_schema(conn: sqlite3.Connection) -> None:
    """계정·이체 스키마를 생성한다."""
    conn.executescript(SCHEMA_SQL)


def _read_balance(conn: sqlite3.Connection, account_id: int) -> int:
    """계정 잔액을 읽는다."""
    row = conn.execute(
        "SELECT balance FROM accounts WHERE id = ?",
        (account_id,),
    ).fetchone()
    if row is None:
        raise LookupError(f"account not found: {account_id}")
    return int(row[0])


class NaiveSqliteStore:
    """기본 sqlite3.connect + with conn + DEFERRED 설계다.

    PRAGMA foreign_keys를 켜지 않아 고아 INSERT와 CASCADE 무시가 조용히 통과한다.
    with conn는 커밋/롤백만 하고 연결을 닫지 않는다.
    DEFERRED에서 동시 read-then-write는 잠금 승격 시 즉시 database is locked가 난다.
    """

    def __init__(self, db_path: DbPath, timeout: float = 5.0) -> None:
        self.db_path = _normalize_db_path(db_path)
        self.timeout = timeout

    def connect(self) -> sqlite3.Connection:
        """기본 isolation_level(DEFERRED)로 연결한다."""
        return sqlite3.connect(self.db_path, timeout=self.timeout)

    def initialize_schema(self) -> None:
        """스키마를 생성한다. foreign_keys는 켜지 않는다."""
        with self.connect() as conn:
            _execute_schema(conn)

    def create_account(self, name: str, balance: int) -> int:
        """계정을 만들고 id를 반환한다."""
        with self.connect() as conn:
            cursor = conn.execute(
                "INSERT INTO accounts (name, balance) VALUES (?, ?)",
                (name, balance),
            )
            return int(cursor.lastrowid)

    def insert_transfer(self, account_id: int, amount: int) -> int:
        """이체를 삽입한다. 존재하지 않는 account_id도 조용히 성공한다."""
        with self.connect() as conn:
            cursor = conn.execute(
                "INSERT INTO transfers (account_id, amount) VALUES (?, ?)",
                (account_id, amount),
            )
            return int(cursor.lastrowid)

    def delete_account(self, account_id: int) -> None:
        """계정을 삭제한다. CASCADE는 foreign_keys=OFF라 무시된다."""
        with self.connect() as conn:
            conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))

    def count_transfers(self) -> int:
        """이체 행 수를 반환한다."""
        with self.connect() as conn:
            row = conn.execute("SELECT COUNT(*) FROM transfers").fetchone()
            return int(row[0])

    def count_transfers_for_account(self, account_id: int) -> int:
        """특정 계정 이체 행 수를 반환한다."""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM transfers WHERE account_id = ?",
                (account_id,),
            ).fetchone()
            return int(row[0])

    def get_balance(self, account_id: int) -> int:
        """계정 잔액을 반환한다."""
        with self.connect() as conn:
            return _read_balance(conn, account_id)

    def get_foreign_keys_pragma(self) -> int:
        """현재 연결의 foreign_keys 프라그마 값을 반환한다."""
        with self.connect() as conn:
            row = conn.execute("PRAGMA foreign_keys").fetchone()
            return int(row[0])

    def open_with_conn_without_closing(self) -> sqlite3.Connection:
        """with conn 블록 종료 후에도 열린 연결을 반환한다."""
        with self.connect() as conn:
            conn.execute("SELECT 1").fetchone()
            retained = conn
        return retained

    def contend_deferred_read_then_write(
        self,
        account_id: int,
        deltas: Sequence[int],
    ) -> ContentionResult:
        """SELECT → Barrier → UPDATE를 DEFERRED로 동시에 실행한다."""
        if len(deltas) != 2:
            raise ValueError("deltas must contain exactly 2 values")
        barrier = threading.Barrier(2)
        state = _WorkerState()
        started = time.perf_counter()

        def run_worker(delta: int) -> None:
            conn: Optional[sqlite3.Connection] = None
            try:
                conn = self.connect()
                # isolation_level=""는 SELECT만으로 트랜잭션을 열지 않으므로
                # DEFERRED 잠금을 명시적으로 잡아 승격 충돌을 재현한다.
                conn.execute("BEGIN DEFERRED")
                balance = _read_balance(conn, account_id)
                barrier.wait(timeout=5.0)
                conn.execute(
                    "UPDATE accounts SET balance = ? WHERE id = ?",
                    (balance + delta, account_id),
                )
                conn.commit()
                state.successes.append(delta)
            except Exception as err:  # noqa: BLE001 — 경합 오류를 수집한다.
                state.errors.append(f"{type(err).__name__}: {err}")
            finally:
                if conn is not None:
                    conn.close()

        threads = [
            threading.Thread(target=run_worker, args=(int(deltas[0]),), daemon=True),
            threading.Thread(target=run_worker, args=(int(deltas[1]),), daemon=True),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10.0)
        elapsed = time.perf_counter() - started
        final_balance = self.get_balance(account_id)
        return ContentionResult(
            errors=list(state.errors),
            final_balance=final_balance,
            elapsed_seconds=elapsed,
            success_count=len(state.successes),
            error_count=len(state.errors),
        )


class ForeignKeyClosingStore:
    """PRAGMA foreign_keys=ON + contextlib.closing 설계다.

    고아 INSERT는 IntegrityError, 부모 삭제는 CASCADE가 동작하고 연결은 닫힌다.
    트랜잭션은 여전히 DEFERRED라 동시 read-then-write 잠금 승격은 즉시 실패한다.
    """

    def __init__(self, db_path: DbPath, timeout: float = 5.0) -> None:
        self.db_path = _normalize_db_path(db_path)
        self.timeout = timeout

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        """foreign_keys=ON인 연결을 closing으로 관리한다."""
        conn = sqlite3.connect(self.db_path, timeout=self.timeout)
        with closing(conn):
            conn.execute("PRAGMA foreign_keys = ON")
            yield conn

    def initialize_schema(self) -> None:
        """스키마를 생성한다."""
        with self.connection() as conn:
            _execute_schema(conn)
            conn.commit()

    def create_account(self, name: str, balance: int) -> int:
        """계정을 만들고 id를 반환한다."""
        with self.connection() as conn:
            cursor = conn.execute(
                "INSERT INTO accounts (name, balance) VALUES (?, ?)",
                (name, balance),
            )
            account_id = int(cursor.lastrowid)
            conn.commit()
            return account_id

    def insert_transfer(self, account_id: int, amount: int) -> int:
        """이체를 삽입한다. 존재하지 않는 account_id는 IntegrityError다."""
        with self.connection() as conn:
            cursor = conn.execute(
                "INSERT INTO transfers (account_id, amount) VALUES (?, ?)",
                (account_id, amount),
            )
            transfer_id = int(cursor.lastrowid)
            conn.commit()
            return transfer_id

    def delete_account(self, account_id: int) -> None:
        """계정을 삭제한다. CASCADE로 이체도 삭제된다."""
        with self.connection() as conn:
            conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
            conn.commit()

    def count_transfers(self) -> int:
        """이체 행 수를 반환한다."""
        with self.connection() as conn:
            row = conn.execute("SELECT COUNT(*) FROM transfers").fetchone()
            return int(row[0])

    def count_transfers_for_account(self, account_id: int) -> int:
        """특정 계정 이체 행 수를 반환한다."""
        with self.connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM transfers WHERE account_id = ?",
                (account_id,),
            ).fetchone()
            return int(row[0])

    def get_balance(self, account_id: int) -> int:
        """계정 잔액을 반환한다."""
        with self.connection() as conn:
            return _read_balance(conn, account_id)

    def get_foreign_keys_pragma(self) -> int:
        """foreign_keys 프라그마 값을 반환한다."""
        with self.connection() as conn:
            row = conn.execute("PRAGMA foreign_keys").fetchone()
            return int(row[0])

    def get_foreign_keys_on_fresh_connection_without_pragma(self) -> int:
        """프라그마를 켜지 않은 새 연결의 기본값을 반환한다."""
        conn = sqlite3.connect(self.db_path, timeout=self.timeout)
        with closing(conn):
            row = conn.execute("PRAGMA foreign_keys").fetchone()
            return int(row[0])

    def open_and_close_connection(self) -> sqlite3.Connection:
        """closing 종료 후 닫힌 연결 객체를 반환한다."""
        with self.connection() as conn:
            conn.execute("SELECT 1").fetchone()
            retained = conn
        return retained

    def contend_deferred_read_then_write(
        self,
        account_id: int,
        deltas: Sequence[int],
    ) -> ContentionResult:
        """SELECT → Barrier → UPDATE를 DEFERRED로 동시에 실행한다."""
        if len(deltas) != 2:
            raise ValueError("deltas must contain exactly 2 values")
        barrier = threading.Barrier(2)
        state = _WorkerState()
        started = time.perf_counter()

        def run_worker(delta: int) -> None:
            try:
                with self.connection() as conn:
                    conn.execute("BEGIN DEFERRED")
                    balance = _read_balance(conn, account_id)
                    barrier.wait(timeout=5.0)
                    conn.execute(
                        "UPDATE accounts SET balance = ? WHERE id = ?",
                        (balance + delta, account_id),
                    )
                    conn.commit()
                state.successes.append(delta)
            except Exception as err:  # noqa: BLE001 — 경합 오류를 수집한다.
                state.errors.append(f"{type(err).__name__}: {err}")

        threads = [
            threading.Thread(target=run_worker, args=(int(deltas[0]),), daemon=True),
            threading.Thread(target=run_worker, args=(int(deltas[1]),), daemon=True),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10.0)
        elapsed = time.perf_counter() - started
        final_balance = self.get_balance(account_id)
        return ContentionResult(
            errors=list(state.errors),
            final_balance=final_balance,
            elapsed_seconds=elapsed,
            success_count=len(state.successes),
            error_count=len(state.errors),
        )


class StrictImmediateSqliteStore:
    """foreign_keys + busy_timeout + WAL + closing + BEGIN IMMEDIATE 설계다.

    입력 검증, 고아 INSERT 거절, CASCADE, 연결 종료, 동시 쓰기 직렬화,
    중간 예외 롤백과 잠금 해제를 보장한다.
    """

    def __init__(self, db_path: DbPath, busy_timeout_ms: int = 5000) -> None:
        if busy_timeout_ms < 0:
            raise ValueError("busy_timeout_ms must be >= 0")
        raw_path = _normalize_db_path(db_path)
        self.busy_timeout_ms = busy_timeout_ms
        self._uri = False
        self._keeper: Optional[sqlite3.Connection] = None
        if raw_path == ":memory:":
            self.db_path = f"file:strict_ledger_{id(self)}?mode=memory&cache=shared"
            self._uri = True
            # 공유 인메모리 DB는 연결이 모두 닫히면 사라지므로 keeper를 유지한다.
            self._keeper = sqlite3.connect(self.db_path, uri=True)
        else:
            self.db_path = raw_path

    def _open_connection(self) -> sqlite3.Connection:
        """autocommit(isolation_level=None) 연결을 연다."""
        timeout_seconds = self.busy_timeout_ms / 1000.0
        return sqlite3.connect(
            self.db_path,
            timeout=timeout_seconds,
            isolation_level=None,
            uri=self._uri,
        )

    def _configure_connection(self, conn: sqlite3.Connection) -> None:
        """외래키·busy_timeout·WAL을 설정한다."""
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(f"PRAGMA busy_timeout = {int(self.busy_timeout_ms)}")
        if not _is_memory_path(self.db_path):
            conn.execute("PRAGMA journal_mode = WAL")

    @contextmanager
    def transaction(self) -> Generator[sqlite3.Connection, None, None]:
        """BEGIN IMMEDIATE 트랜잭션을 열고 성공 시 커밋, 예외 시 롤백한다."""
        conn = self._open_connection()
        with closing(conn):
            self._configure_connection(conn)
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except Exception:
                if conn.in_transaction:
                    conn.rollback()
                raise
            else:
                if conn.in_transaction:
                    conn.commit()

    def initialize_schema(self) -> None:
        """스키마를 생성한다."""
        with self.transaction() as conn:
            _execute_schema(conn)

    def create_account(self, name: str, balance: int) -> int:
        """계정을 만들고 id를 반환한다."""
        stripped = name.strip()
        if not stripped:
            raise ValueError("account name must not be empty or whitespace")
        with self.transaction() as conn:
            cursor = conn.execute(
                "INSERT INTO accounts (name, balance) VALUES (?, ?)",
                (stripped, balance),
            )
            return int(cursor.lastrowid)

    def insert_transfer(self, account_id: int, amount: int) -> int:
        """이체를 삽입한다. 양수 금액만 허용한다."""
        if amount <= 0:
            raise ValueError("transfer amount must be positive")
        with self.transaction() as conn:
            cursor = conn.execute(
                "INSERT INTO transfers (account_id, amount) VALUES (?, ?)",
                (account_id, amount),
            )
            return int(cursor.lastrowid)

    def delete_account(self, account_id: int) -> None:
        """계정을 삭제한다. CASCADE로 이체도 삭제된다."""
        with self.transaction() as conn:
            conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))

    def count_transfers(self) -> int:
        """이체 행 수를 반환한다."""
        with self.transaction() as conn:
            row = conn.execute("SELECT COUNT(*) FROM transfers").fetchone()
            return int(row[0])

    def count_transfers_for_account(self, account_id: int) -> int:
        """특정 계정 이체 행 수를 반환한다."""
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM transfers WHERE account_id = ?",
                (account_id,),
            ).fetchone()
            return int(row[0])

    def get_balance(self, account_id: int) -> int:
        """계정 잔액을 반환한다."""
        with self.transaction() as conn:
            return _read_balance(conn, account_id)

    def get_foreign_keys_pragma(self) -> int:
        """foreign_keys 프라그마 값을 반환한다."""
        with self.transaction() as conn:
            row = conn.execute("PRAGMA foreign_keys").fetchone()
            return int(row[0])

    def open_and_close_connection(self) -> sqlite3.Connection:
        """트랜잭션 종료 후 닫힌 연결 객체를 반환한다."""
        with self.transaction() as conn:
            conn.execute("SELECT 1").fetchone()
            retained = conn
        return retained

    def apply_balance_delta(self, account_id: int, delta: int) -> int:
        """잔액에 delta를 더하고 새 잔액을 반환한다."""
        with self.transaction() as conn:
            balance = _read_balance(conn, account_id)
            new_balance = balance + delta
            conn.execute(
                "UPDATE accounts SET balance = ? WHERE id = ?",
                (new_balance, account_id),
            )
            return new_balance

    def run_failing_transfer_then_raise(
        self,
        account_id: int,
        amount: int,
        message: str = "boom",
    ) -> None:
        """이체 INSERT 후 예외를 던져 트랜잭션 롤백을 유도한다."""
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO transfers (account_id, amount) VALUES (?, ?)",
                (account_id, amount),
            )
            raise RuntimeError(message)

    def contend_immediate_read_then_write(
        self,
        account_id: int,
        deltas: Sequence[int],
    ) -> ContentionResult:
        """Barrier 후 BEGIN IMMEDIATE → SELECT → UPDATE를 동시에 실행한다."""
        if len(deltas) != 2:
            raise ValueError("deltas must contain exactly 2 values")
        barrier = threading.Barrier(2)
        state = _WorkerState()
        started = time.perf_counter()

        def run_worker(delta: int) -> None:
            try:
                barrier.wait(timeout=5.0)
                with self.transaction() as conn:
                    balance = _read_balance(conn, account_id)
                    conn.execute(
                        "UPDATE accounts SET balance = ? WHERE id = ?",
                        (balance + delta, account_id),
                    )
                state.successes.append(delta)
            except Exception as err:  # noqa: BLE001 — 경합 오류를 수집한다.
                state.errors.append(f"{type(err).__name__}: {err}")

        threads = [
            threading.Thread(target=run_worker, args=(int(deltas[0]),), daemon=True),
            threading.Thread(target=run_worker, args=(int(deltas[1]),), daemon=True),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10.0)
        elapsed = time.perf_counter() - started
        final_balance = self.get_balance(account_id)
        return ContentionResult(
            errors=list(state.errors),
            final_balance=final_balance,
            elapsed_seconds=elapsed,
            success_count=len(state.successes),
            error_count=len(state.errors),
        )
