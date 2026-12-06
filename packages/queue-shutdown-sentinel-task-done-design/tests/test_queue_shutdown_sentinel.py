"""queue.Queue 종료 신호와 task_done 설계를 검증한다."""

import queue
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from queue_shutdown_probe import compare_strategies
from work_queue_shutdown import (
    QueueShutdownResult,
    run_per_consumer_sentinel,
    run_single_sentinel,
    run_with_finally_task_done,
    run_with_shutdown,
)


class TestSingleSentinelFailure(unittest.TestCase):
    """single_sentinel의 실패 동작을 고정한다."""
    
    def test_single_sentinel_leaves_consumers_alive(self):
        """sentinel 하나는 소비자 N-1개를 멈춘 상태로 남긴다."""
        result = run_single_sentinel([1, 2, 3, 4, 5, 6], 3, wait=0.3)
        self.assertEqual(result.alive_consumers, 2)
        self.assertEqual(len(result.processed_items), 6)
        self.assertEqual(result.join_completed, True)
        self.assertEqual(result.unfinished_tasks, 0)
        self.assertEqual(result.strategy, "single_sentinel")
    
    def test_single_sentinel_one_consumer_works(self):
        """소비자 1개일 때는 정상 종료한다."""
        result = run_single_sentinel([1, 2, 3], 1, wait=0.3)
        self.assertEqual(result.alive_consumers, 0)
        self.assertEqual(len(result.processed_items), 3)
        self.assertEqual(result.join_completed, True)


class TestPerConsumerSentinelSuccess(unittest.TestCase):
    """per_consumer_sentinel의 정상 동작을 고정한다."""
    
    def test_all_consumers_exit(self):
        """소비자 수만큼 sentinel을 넣으면 모든 소비자가 종료한다."""
        result = run_per_consumer_sentinel([1, 2, 3, 4, 5, 6], 3, wait=0.3)
        self.assertEqual(result.alive_consumers, 0)
        self.assertEqual(result.join_completed, True)
        self.assertEqual(result.unfinished_tasks, 0)
        self.assertEqual(result.strategy, "per_consumer_sentinel")
    
    def test_all_items_processed(self):
        """모든 항목이 처리된다."""
        result = run_per_consumer_sentinel([1, 2, 3, 4, 5, 6], 3, wait=0.3)
        self.assertEqual(sorted(result.processed_items), [1, 2, 3, 4, 5, 6])
    
    def test_original_items_unchanged(self):
        """원본 items 목록은 변경되지 않는다."""
        original = [3, 1, 2]
        result = run_per_consumer_sentinel(original, 2, wait=0.3)
        self.assertEqual(original, [3, 1, 2])
        self.assertEqual(sorted(result.processed_items), [1, 2, 3])
    
    def test_empty_items(self):
        """빈 작업도 모든 소비자를 종료시킨다."""
        result = run_per_consumer_sentinel([], 3, wait=0.3)
        self.assertEqual(result.alive_consumers, 0)
        self.assertEqual(result.join_completed, True)
        self.assertEqual(len(result.processed_items), 0)
    
    def test_single_consumer(self):
        """소비자 1개도 정상 동작한다."""
        result = run_per_consumer_sentinel([1, 2, 3], 1, wait=0.3)
        self.assertEqual(result.alive_consumers, 0)
        self.assertEqual(sorted(result.processed_items), [1, 2, 3])
    
    def test_more_consumers_than_items(self):
        """소비자 수가 작업 수보다 많아도 모든 소비자가 종료한다."""
        result = run_per_consumer_sentinel([1, 2], 5, wait=0.3)
        self.assertEqual(result.alive_consumers, 0)
        self.assertEqual(sorted(result.processed_items), [1, 2])


class TestShutdownVersionBranch(unittest.TestCase):
    """run_with_shutdown의 버전 분기를 고정한다."""
    
    def test_shutdown_or_fallback(self):
        """3.13+는 shutdown, 3.12는 fallback을 쓴다."""
        result = run_with_shutdown([1, 2, 3], 2, wait=0.3)
        has_shutdown = hasattr(queue.Queue, "shutdown")
        if has_shutdown:
            self.assertEqual(result.strategy, "shutdown")
        else:
            self.assertEqual(result.strategy, "per_consumer_sentinel_as_fallback")
        self.assertEqual(result.alive_consumers, 0)
        self.assertEqual(result.join_completed, True)
        self.assertEqual(sorted(result.processed_items), [1, 2, 3])


class TestShutdownBehavior(unittest.TestCase):
    """3.13+ shutdown 동작을 고정한다 (3.12는 skip)."""
    
    def setUp(self):
        self.has_shutdown = hasattr(queue.Queue, "shutdown")
        if not self.has_shutdown:
            self.skipTest("Python 3.13+ only")
    
    def test_shutdown_wakes_blocked_get(self):
        """shutdown()은 블록된 get()을 깨운다."""
        q = queue.Queue()
        ShutDown = getattr(queue, "ShutDown")
        got_shutdown = threading.Event()
        started = threading.Event()
        
        def consumer():
            started.set()
            try:
                q.get()
            except ShutDown:
                got_shutdown.set()
        
        t = threading.Thread(target=consumer, daemon=True)
        t.start()
        self.assertTrue(started.wait(timeout=0.5))
        
        # get() 진입 전이든 블록 중이든 빈 큐 + shutdown이면 ShutDown이 난다.
        q.shutdown()
        t.join(timeout=0.5)
        
        self.assertTrue(got_shutdown.is_set())
        self.assertFalse(t.is_alive())
    
    def test_shutdown_immediate_clears_queue(self):
        """shutdown(immediate=True)는 남은 항목을 버린다."""
        q = queue.Queue()
        q.put(1)
        q.put(2)
        
        q.shutdown(immediate=True)
        
        self.assertEqual(q.unfinished_tasks, 0)
        
        ShutDown = getattr(queue, "ShutDown")
        with self.assertRaises(ShutDown):
            q.get()
    
    def test_shutdown_allows_remaining_get(self):
        """shutdown(immediate=False)는 남은 항목을 get할 수 있다."""
        q = queue.Queue()
        q.put(1)
        q.put(2)
        
        q.shutdown(immediate=False)
        
        self.assertEqual(q.get(), 1)
        self.assertEqual(q.get(), 2)
        
        ShutDown = getattr(queue, "ShutDown")
        with self.assertRaises(ShutDown):
            q.get()
    
    def test_shutdown_rejects_new_put(self):
        """shutdown() 후 put은 ShutDown을 낸다."""
        q = queue.Queue()
        q.shutdown()
        
        ShutDown = getattr(queue, "ShutDown")
        with self.assertRaises(ShutDown):
            q.put(1)


class TestFinallyTaskDoneSuccess(unittest.TestCase):
    """finally_task_done의 정상 동작을 고정한다."""
    
    def test_all_items_processed_on_success(self):
        """handler가 모두 성공하면 모든 항목이 처리된다."""
        result = run_with_finally_task_done([1, 2, 3, 4], 2, lambda x: x * 2, wait=0.3)
        self.assertEqual(result.alive_consumers, 0)
        self.assertEqual(result.join_completed, True)
        self.assertEqual(sorted(result.processed_items), [1, 2, 3, 4])
        self.assertEqual(len(result.failed_items), 0)
        self.assertEqual(result.strategy, "finally_task_done")
    
    def test_handler_exception_does_not_block_join(self):
        """handler 예외가 join을 막지 않는다."""
        def handler(x):
            if x == 3:
                raise ValueError("test error")
            return x
        
        result = run_with_finally_task_done([1, 2, 3, 4], 2, handler, wait=0.3)
        self.assertEqual(result.alive_consumers, 0)
        self.assertEqual(result.join_completed, True)
        self.assertEqual(sorted(result.processed_items), [1, 2, 4])
        self.assertEqual(len(result.failed_items), 1)
        self.assertIn((3, "ValueError", "test error"), result.failed_items)
    
    def test_multiple_exceptions_collected(self):
        """여러 예외가 모두 수집된다."""
        def handler(x):
            if x in [2, 4]:
                raise RuntimeError(f"fail {x}")
            return x
        
        result = run_with_finally_task_done([1, 2, 3, 4, 5], 3, handler, wait=0.3)
        self.assertEqual(result.alive_consumers, 0)
        self.assertEqual(result.join_completed, True)
        self.assertEqual(sorted(result.processed_items), [1, 3, 5])
        self.assertEqual(len(result.failed_items), 2)
        
        failed_items_sorted = sorted(result.failed_items, key=lambda x: x[0])
        self.assertEqual(failed_items_sorted[0][0], 2)
        self.assertEqual(failed_items_sorted[0][1], "RuntimeError")
        self.assertIn("fail 2", failed_items_sorted[0][2])
        self.assertEqual(failed_items_sorted[1][0], 4)
        self.assertEqual(failed_items_sorted[1][1], "RuntimeError")
        self.assertIn("fail 4", failed_items_sorted[1][2])
    
    def test_empty_items(self):
        """빈 작업도 정상 동작한다."""
        result = run_with_finally_task_done([], 2, lambda x: x, wait=0.3)
        self.assertEqual(result.alive_consumers, 0)
        self.assertEqual(len(result.processed_items), 0)
        self.assertEqual(len(result.failed_items), 0)


class TestInputValidation(unittest.TestCase):
    """입력 검증을 고정한다."""
    
    def test_consumers_zero_rejected(self):
        """consumers가 0이면 ValueError를 낸다."""
        with self.assertRaisesRegex(ValueError, r"1 이상"):
            run_single_sentinel([1], 0, wait=0.3)
        with self.assertRaisesRegex(ValueError, r"1 이상"):
            run_per_consumer_sentinel([1], 0, wait=0.3)
        with self.assertRaisesRegex(ValueError, r"1 이상"):
            run_with_shutdown([1], 0, wait=0.3)
        with self.assertRaisesRegex(ValueError, r"1 이상"):
            run_with_finally_task_done([1], 0, lambda x: x, wait=0.3)
    
    def test_consumers_negative_rejected(self):
        """consumers가 음수면 ValueError를 낸다."""
        with self.assertRaisesRegex(ValueError, r"1 이상"):
            run_single_sentinel([1], -1, wait=0.3)
    
    def test_wait_zero_rejected(self):
        """wait가 0이면 ValueError를 낸다."""
        with self.assertRaisesRegex(ValueError, r"0 초과"):
            run_single_sentinel([1], 1, wait=0)
        with self.assertRaisesRegex(ValueError, r"0 초과"):
            run_per_consumer_sentinel([1], 1, wait=0)
        with self.assertRaisesRegex(ValueError, r"0 초과"):
            run_with_shutdown([1], 1, wait=0)
        with self.assertRaisesRegex(ValueError, r"0 초과"):
            run_with_finally_task_done([1], 1, lambda x: x, wait=0)
    
    def test_wait_negative_rejected(self):
        """wait가 음수면 ValueError를 낸다."""
        with self.assertRaisesRegex(ValueError, r"0 초과"):
            run_single_sentinel([1], 1, wait=-0.1)
    
    def test_items_with_none_rejected(self):
        """items에 None이 포함되면 ValueError를 낸다."""
        with self.assertRaisesRegex(ValueError, r"sentinel"):
            run_single_sentinel([1, None, 2], 1, wait=0.3)
        with self.assertRaisesRegex(ValueError, r"sentinel"):
            run_per_consumer_sentinel([1, None, 2], 1, wait=0.3)
        with self.assertRaisesRegex(ValueError, r"sentinel"):
            run_with_shutdown([1, None, 2], 1, wait=0.3)
        with self.assertRaisesRegex(ValueError, r"sentinel"):
            run_with_finally_task_done([1, None, 2], 1, lambda x: x, wait=0.3)


class TestTaskDoneMissing(unittest.TestCase):
    """task_done 누락 시 join이 미완료됨을 고정한다."""
    
    def test_missing_task_done_blocks_join(self):
        """task_done을 호출하지 않으면 join이 완료되지 않는다."""
        q = queue.Queue()
        processed = []
        
        def consumer_no_task_done():
            item = q.get()
            processed.append(item)
        
        t = threading.Thread(target=consumer_no_task_done, daemon=True)
        t.start()
        
        q.put(1)
        t.join(timeout=0.3)
        
        join_done = threading.Event()
        def try_join():
            q.join()
            join_done.set()
        
        join_thread = threading.Thread(target=try_join, daemon=True)
        join_thread.start()
        join_thread.join(timeout=0.3)
        
        self.assertFalse(join_done.is_set())
        self.assertEqual(q.unfinished_tasks, 1)
        # 정리: 빠진 task_done을 채워 join 스레드를 끝낸다.
        q.task_done()
        join_thread.join(timeout=0.5)
        self.assertTrue(join_done.is_set())
        self.assertFalse(join_thread.is_alive())


class TestTaskDoneExcess(unittest.TestCase):
    """task_done 초과 호출 시 ValueError를 고정한다."""
    
    def test_task_done_on_empty_queue_raises(self):
        """빈 큐에 task_done을 호출하면 ValueError를 낸다."""
        q = queue.Queue()
        with self.assertRaisesRegex(ValueError, r"too many times"):
            q.task_done()
    
    def test_task_done_twice_raises(self):
        """같은 항목에 task_done을 두 번 호출하면 ValueError를 낸다."""
        q = queue.Queue()
        q.put(1)
        q.get()
        q.task_done()
        with self.assertRaisesRegex(ValueError, r"too many times"):
            q.task_done()


class TestBoundedWait(unittest.TestCase):
    """실행 함수가 wait 안에서 돌아오고 join 미완료를 실제로 보고하는지 고정한다."""
    
    def test_single_sentinel_returns_within_bound(self):
        """소비자가 남아도 wait 근처에서 돌아온다(0.3초 + 여유 1초)."""
        start = time.monotonic()
        result = run_single_sentinel([1, 2, 3], 4, wait=0.3)
        self.assertLess(time.monotonic() - start, 1.3)
        self.assertEqual(result.alive_consumers, 3)
    
    def test_normal_design_does_not_wait_full_timeout(self):
        """정상 설계는 wait 전체를 기다리지 않는다(wait 5초, 2초 안에 끝남)."""
        start = time.monotonic()
        result = run_per_consumer_sentinel([1, 2, 3], 2, wait=5.0)
        self.assertLess(time.monotonic() - start, 2.0)
        self.assertTrue(result.join_completed)
    
    def test_base_exception_leaves_join_incomplete_within_bound(self):
        """SystemExit은 수집하지 않는다: 소비자 1개가 끝나 남은 항목이 남고 join은 wait 안에 미완료로 보고된다."""
        def handler(x):
            if x == 2:
                raise SystemExit("stop")
            return x
        
        # 호출 자체를 daemon 스레드에서 돌려, 대기가 무한해지는 회귀도 2초 뒤 실패로 드러낸다.
        box = {}
        finished = threading.Event()
        
        def call():
            box["result"] = run_with_finally_task_done([1, 2, 3, 4], 1, handler, wait=0.3)
            finished.set()
        
        start = time.monotonic()
        threading.Thread(target=call, daemon=True).start()
        self.assertTrue(finished.wait(timeout=2.0), "run_with_finally_task_done이 2초 안에 돌아오지 않았다")
        self.assertLess(time.monotonic() - start, 1.3)
        result = box["result"]
        self.assertFalse(result.join_completed)
        self.assertEqual(result.processed_items, [1])
        self.assertEqual(result.unfinished_tasks, 3)
        self.assertEqual(result.alive_consumers, 0)


class TestThreadCleanup(unittest.TestCase):
    """테스트 사이 스레드 누수가 없는지 확인한다."""
    
    def test_thread_count_stable(self):
        """여러 테스트를 실행해도 스레드 수가 증가하지 않는다."""
        initial_count = threading.active_count()
        
        for _ in range(3):
            run_single_sentinel([1, 2], 3, wait=0.2)
            run_per_consumer_sentinel([1, 2], 2, wait=0.2)
            run_with_shutdown([1, 2], 2, wait=0.2)
            run_with_finally_task_done([1, 2], 2, lambda x: x, wait=0.2)
        
        # 정리 단계가 끝난 스레드를 Event 없이 확인하므로 짧은 마감까지 다시 센다.
        deadline = time.monotonic() + 1.0
        while threading.active_count() != initial_count and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(threading.active_count(), initial_count)


class TestCompareStrategiesExecutable(unittest.TestCase):
    """compare_strategies가 실행 가능한지 확인한다."""
    
    def test_compare_runs(self):
        """compare_strategies가 결과를 돌려준다."""
        results = compare_strategies()
        self.assertIsInstance(results, list)
        self.assertGreater(len(results), 0)
        for item in results:
            self.assertIn("scenario", item)
            self.assertIn("strategy", item)
            self.assertIn("processed_count", item)
            self.assertIn("alive_consumers", item)
            self.assertIn("join_completed", item)


if __name__ == "__main__":
    unittest.main()
