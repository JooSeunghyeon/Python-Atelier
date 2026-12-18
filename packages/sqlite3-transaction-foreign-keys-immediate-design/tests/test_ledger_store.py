"""sqlite3 외래키·연결 수명·DEFERRED vs BEGIN IMMEDIATE 설계를 검증한다."""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from ledger_store import (
    ForeignKeyClosingStore,
    NaiveSqliteStore,
    StrictImmediateSqliteStore,
)


class TestNaiveForeignKeysOff(unittest.TestCase):
    """NaiveSqliteStore의 foreign_keys 기본 OFF 실패를 고정한다."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmp.name) / "naive.db")
        self.store = NaiveSqliteStore(self.db_path, timeout=5.0)
        self.store.initialize_schema()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_foreign_keys_pragma_defaults_to_off(self) -> None:
        self.assertEqual(self.store.get_foreign_keys_pragma(), 0)

    def test_orphan_transfer_insert_silently_succeeds(self) -> None:
        transfer_id = self.store.insert_transfer(account_id=999, amount=100)
        self.assertGreater(transfer_id, 0)
        self.assertEqual(self.store.count_transfers(), 1)

    def test_delete_account_leaves_orphan_transfers(self) -> None:
        account_id = self.store.create_account("alice", 1000)
        self.store.insert_transfer(account_id, 50)
        self.store.delete_account(account_id)
        self.assertEqual(self.store.count_transfers_for_account(account_id), 1)
        self.assertEqual(self.store.count_transfers(), 1)


class TestNaiveConnectionLifetime(unittest.TestCase):
    """with conn가 연결을 닫지 않음을 고정한다."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmp.name) / "naive_conn.db")
        self.store = NaiveSqliteStore(self.db_path, timeout=5.0)
        self.store.initialize_schema()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_with_conn_commits_but_does_not_close(self) -> None:
        retained = self.store.open_with_conn_without_closing()
        try:
            row = retained.execute("SELECT 1").fetchone()
            self.assertEqual(row, (1,))
        finally:
            retained.close()


class TestNaiveDeferredContention(unittest.TestCase):
    """DEFERRED read-then-write가 즉시 database is locked를 냄을 고정한다."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmp.name) / "naive_race.db")
        self.store = NaiveSqliteStore(self.db_path, timeout=5.0)
        self.store.initialize_schema()
        self.account_id = self.store.create_account("bob", 1000)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_deferred_lock_upgrade_fails_immediately(self) -> None:
        result = self.store.contend_deferred_read_then_write(
            self.account_id,
            (10, 20),
        )
        self.assertGreaterEqual(result.error_count, 1)
        self.assertTrue(
            any("OperationalError" in err and "locked" in err for err in result.errors),
            msg=f"expected locked OperationalError, got {result.errors!r}",
        )
        self.assertLess(result.elapsed_seconds, 2.0)


class TestForeignKeyClosingStore(unittest.TestCase):
    """ForeignKeyClosingStore의 FK·closing·DEFERRED 경계를 고정한다."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmp.name) / "fk.db")
        self.store = ForeignKeyClosingStore(self.db_path, timeout=5.0)
        self.store.initialize_schema()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_foreign_keys_pragma_is_on(self) -> None:
        self.assertEqual(self.store.get_foreign_keys_pragma(), 1)

    def test_foreign_keys_pragma_is_per_connection(self) -> None:
        self.assertEqual(self.store.get_foreign_keys_pragma(), 1)
        self.assertEqual(
            self.store.get_foreign_keys_on_fresh_connection_without_pragma(),
            0,
        )

    def test_orphan_transfer_raises_integrity_error(self) -> None:
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.insert_transfer(account_id=999, amount=100)
        self.assertEqual(self.store.count_transfers(), 0)

    def test_delete_account_cascades_transfers(self) -> None:
        account_id = self.store.create_account("carol", 500)
        self.store.insert_transfer(account_id, 40)
        self.store.delete_account(account_id)
        self.assertEqual(self.store.count_transfers(), 0)

    def test_closing_closes_connection(self) -> None:
        retained = self.store.open_and_close_connection()
        with self.assertRaises(sqlite3.ProgrammingError):
            retained.execute("SELECT 1")

    def test_deferred_contention_still_fails_immediately(self) -> None:
        account_id = self.store.create_account("dave", 1000)
        result = self.store.contend_deferred_read_then_write(
            account_id,
            (15, 25),
        )
        self.assertGreaterEqual(result.error_count, 1)
        self.assertTrue(
            any("OperationalError" in err and "locked" in err for err in result.errors),
            msg=f"expected locked OperationalError, got {result.errors!r}",
        )
        self.assertLess(result.elapsed_seconds, 2.0)


class TestStrictImmediateSqliteStore(unittest.TestCase):
    """StrictImmediateSqliteStore의 보장과 검증을 고정한다."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmp.name) / "strict.db")
        self.store = StrictImmediateSqliteStore(self.db_path, busy_timeout_ms=5000)
        self.store.initialize_schema()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_rejects_negative_busy_timeout(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            StrictImmediateSqliteStore(self.db_path, busy_timeout_ms=-1)
        self.assertIn("busy_timeout_ms", str(ctx.exception))

    def test_rejects_empty_account_name(self) -> None:
        with self.assertRaises(ValueError):
            self.store.create_account("   ", 100)
        with self.assertRaises(ValueError):
            self.store.create_account("", 100)

    def test_rejects_non_positive_transfer_amount(self) -> None:
        account_id = self.store.create_account("erin", 100)
        with self.assertRaises(ValueError):
            self.store.insert_transfer(account_id, 0)
        with self.assertRaises(ValueError):
            self.store.insert_transfer(account_id, -5)

    def test_orphan_transfer_raises_integrity_error(self) -> None:
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.insert_transfer(account_id=999, amount=10)
        self.assertEqual(self.store.count_transfers(), 0)

    def test_delete_account_cascades_transfers(self) -> None:
        account_id = self.store.create_account("frank", 200)
        self.store.insert_transfer(account_id, 30)
        self.store.delete_account(account_id)
        self.assertEqual(self.store.count_transfers(), 0)

    def test_connection_closed_after_transaction(self) -> None:
        retained = self.store.open_and_close_connection()
        with self.assertRaises(sqlite3.ProgrammingError):
            retained.execute("SELECT 1")

    def test_immediate_contention_serializes_without_errors(self) -> None:
        initial = 1000
        delta1 = 10
        delta2 = 20
        account_id = self.store.create_account("grace", initial)
        result = self.store.contend_immediate_read_then_write(
            account_id,
            (delta1, delta2),
        )
        self.assertEqual(result.error_count, 0)
        self.assertEqual(result.errors, [])
        self.assertEqual(result.success_count, 2)
        self.assertEqual(result.final_balance, initial + delta1 + delta2)

    def test_mid_transaction_exception_rolls_back_and_releases_lock(self) -> None:
        account_id = self.store.create_account("hank", 300)
        with self.assertRaises(RuntimeError):
            self.store.run_failing_transfer_then_raise(account_id, 70, "boom")
        self.assertEqual(self.store.count_transfers(), 0)
        transfer_id = self.store.insert_transfer(account_id, 11)
        self.assertGreater(transfer_id, 0)
        self.assertEqual(self.store.count_transfers(), 1)
        self.assertEqual(self.store.get_balance(account_id), 300)

    def test_memory_database_support(self) -> None:
        store = StrictImmediateSqliteStore(":memory:", busy_timeout_ms=1000)
        store.initialize_schema()
        account_id = store.create_account("ivy", 50)
        store.insert_transfer(account_id, 5)
        self.assertEqual(store.get_balance(account_id), 50)
        self.assertEqual(store.count_transfers(), 1)
        self.assertEqual(store.get_foreign_keys_pragma(), 1)

    def test_threads_join_without_leaks_on_immediate_contention(self) -> None:
        account_id = self.store.create_account("jade", 1000)
        before = {thread.ident for thread in threading.enumerate()}
        result = self.store.contend_immediate_read_then_write(account_id, (1, 2))
        self.assertEqual(result.error_count, 0)
        after = {thread.ident for thread in threading.enumerate()}
        leaked = after - before
        self.assertEqual(leaked, set())


class TestStrictImmediateAppliesDelta(unittest.TestCase):
    """단일 쓰기 경로가 BEGIN IMMEDIATE로 동작함을 확인한다."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmp.name) / "delta.db")
        self.store = StrictImmediateSqliteStore(self.db_path, busy_timeout_ms=5000)
        self.store.initialize_schema()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_apply_balance_delta(self) -> None:
        account_id = self.store.create_account("kyle", 100)
        actual = self.store.apply_balance_delta(account_id, 7)
        self.assertEqual(actual, 107)
        self.assertEqual(self.store.get_balance(account_id), 107)


if __name__ == "__main__":
    unittest.main()
