import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tests.support import LiveFixture, submission


SHIFT_1 = [(80, 70, 30), (120, 70, 30)]


class WithdrawalFlowTests(unittest.TestCase):
    def apply(self, live, microphone_id, frame_no=1):
        return live.ok('withdraw-voice', program_id='river',
                       frame_no=frame_no, microphone_id=microphone_id)

    def issue(self, live, frame_no, reader):
        live.bind(reader)
        return live.audio(frame_no, headset_id='H')

    def stop_source(self, live):
        live.runtime.close_source()

    def test_unknown_references(self):
        with LiveFixture() as live:
            live.configure(frame_samples=2)
            live.stock(1, SHIFT_1)
            for payload in (
                {'program_id': 'river', 'frame_no': 55, 'microphone_id': 'mic-a'},
                {'program_id': 'river', 'frame_no': 1, 'microphone_id': 'foreign'},
                {'program_id': 'foreign', 'frame_no': 1, 'microphone_id': 'mic-a'},
            ):
                with self.subTest(payload=payload):
                    status, error = live.call('withdraw-voice', **payload)
                    self.assertEqual(status, 404)
                    self.assertNotIn('withdrawal_id', error)
            for payload in (
                {'program_id': 'river', 'frame_no': 1},
                {'program_id': 'river', 'frame_no': 1, 'microphone_id': ''},
                {'program_id': 'river', 'frame_no': True, 'microphone_id': 'mic-a'},
            ):
                with self.subTest(payload=payload):
                    status, error = live.call('withdraw-voice', **payload)
                    self.assertEqual((status, error['error']), (400, 'INVALID_REQUEST'))

    def test_repeat_returns_original_ids(self):
        with LiveFixture() as live:
            live.configure(frame_samples=2)
            receipt = live.stock(1, SHIFT_1)
            first = self.apply(live, 'mic-a')
            self.assertEqual(first['receipt_order'], receipt['receipt_order'])
            self.assertIsInstance(first['withdrawal_id'], int)
            self.assertGreater(first['withdrawal_id'], 0)
            second = self.apply(live, 'mic-b')
            self.assertNotEqual(first['withdrawal_id'], second['withdrawal_id'])
            self.assertEqual(self.apply(live, 'mic-a'), first)
            self.assertEqual(self.apply(live, 'mic-b'), second)
            self.assertEqual(self.apply(live, 'mic-a'), first)

    def test_reopen_keeps_withdrawals(self):
        with TemporaryDirectory() as directory:
            database = Path(directory) / 'shift.sqlite3'
            with LiveFixture(database) as live:
                live.configure(frame_samples=2)
                live.stock(1, SHIFT_1)
                live.stock(2, SHIFT_1)
                first = self.apply(live, 'mic-a')
                self.stop_source(live)
                before = live.audio(1)
            with LiveFixture(database) as live:
                self.stop_source(live)
                self.assertEqual(self.apply(live, 'mic-a'), first)
                after = live.audio(1)
                self.assertEqual(after['samples'], before['samples'])
                self.assertEqual(after['receipt_order'], before['receipt_order'])
                self.assertEqual(live.audio(2)['samples'], [127, 127])

    def test_shift_table(self):
        with LiveFixture() as live:
            live.configure(frame_samples=2)
            receipt = live.stock(1, SHIFT_1)
            self.stop_source(live)
            public = live.audio(1)
            monitor_a = self.issue(live, 1, 'a')
            monitor_b = self.issue(live, 1, 'b')
            self.assertEqual(public['samples'], [127, 127])
            self.assertEqual(monitor_a['samples'], [110, 127])
            self.assertEqual(monitor_b['samples'], [127, 127])
            self.assertEqual(public['used_microphone_ids'], ['mic-a', 'mic-b'])
            self.assertEqual(monitor_a['used_microphone_ids'], ['mic-b'])
            self.assertEqual(monitor_b['used_microphone_ids'], ['mic-a'])

            withdrawn_a = self.apply(live, 'mic-a')
            self.assertEqual(live.replay(monitor_a), monitor_a)
            mid_public = live.audio(1)
            mid_a = self.issue(live, 1, 'a')
            mid_b = self.issue(live, 1, 'b')
            self.assertEqual(mid_public['samples'], [110, 127])
            self.assertEqual(mid_a['samples'], [110, 127])
            self.assertEqual(mid_b['samples'], [80, 120])
            self.assertEqual(mid_public['used_microphone_ids'], ['mic-b'])
            self.assertEqual(mid_a['used_microphone_ids'], ['mic-b'])
            self.assertEqual(mid_b['used_microphone_ids'], [])
            for delivery in (mid_public, mid_a, mid_b):
                self.assertEqual(delivery['receipt_order'], receipt['receipt_order'])
                self.assertEqual(delivery['provenance']['frame_no'], 1)

            withdrawn_b = self.apply(live, 'mic-b')
            last = [live.audio(1), self.issue(live, 1, 'a'), self.issue(live, 1, 'b')]
            for delivery in last:
                self.assertEqual(delivery['samples'], [80, 120])
                self.assertEqual(delivery['used_microphone_ids'], [])
                self.assertEqual(delivery['receipt_order'], receipt['receipt_order'])

            self.assertEqual(live.replay(mid_b), mid_b)
            for delivery, ids in (
                (public, {withdrawn_a['withdrawal_id']}),
                (monitor_a, {withdrawn_b['withdrawal_id']}),
                (monitor_b, {withdrawn_a['withdrawal_id']}),
                (mid_public, {withdrawn_b['withdrawal_id']}),
                (mid_a, {withdrawn_b['withdrawal_id']}),
                (mid_b, set()),
            ):
                status, body = live.call('replay', delivery_id=delivery['delivery_id'])
                if ids:
                    self.assertEqual(status, 410)
                    self.assertIn(body['withdrawal_id'], ids)
                    self.assertNotIn('samples', body)
                    self.assertNotIn('provenance', body)
                else:
                    self.assertEqual((status, body), (200, delivery))

    def test_late_accept_keeps_withdrawal(self):
        with LiveFixture() as live:
            live.configure(frame_samples=2)
            packet = live.seal(1, SHIFT_1)
            receipt = live.accept(packet)
            live.stock(2, SHIFT_1)
            self.stop_source(live)
            withdrawn = self.apply(live, 'mic-a')
            status, body = live.call('accept', **packet)
            self.assertIn(status, (200, 409))
            if status == 200:
                self.assertEqual(body, receipt)
            after = live.audio(1)
            self.assertEqual(after['samples'], [110, 127])
            self.assertEqual(after['receipt_order'], receipt['receipt_order'])
            self.assertEqual(live.audio(2)['samples'], [127, 127])
            self.assertEqual(self.apply(live, 'mic-a'), withdrawn)

    def test_withdrawn_source_purged(self):
        with LiveFixture() as live:
            live.configure(frame_samples=2)
            live.stock(1, SHIFT_1)
            self.stop_source(live)
            old_public = live.audio(1)
            old_a = self.issue(live, 1, 'a')
            withdrawn = self.apply(live, 'mic-a')
            with live.runtime.connection() as db:
                packet = db.execute('''
                    SELECT packet FROM receipts WHERE program_id = 'river' AND frame_no = '1'
                ''').fetchone()[0]
                sealed = json.loads(packet)
                self.assertEqual([item['microphone_id'] for item in sealed['microphones']],
                                 ['mic-b'])
                self.assertEqual(sealed['public_pcm'], [110, 127])
                self.assertEqual(sealed['linear_sum'], [110, 150])
                rows = db.execute(
                    'SELECT delivery_id, snapshot, used_microphone_ids, '
                    'withdrawn_withdrawal_id FROM deliveries ORDER BY delivery_id'
                ).fetchall()
            by_id = {row[0]: row[1:] for row in rows}
            live_public = by_id[old_public['delivery_id']]
            self.assertEqual(live_public[0], '')
            self.assertEqual(live_public[2], withdrawn['withdrawal_id'])
            kept_a = by_id[old_a['delivery_id']]
            self.assertIn('mic-b', json.loads(kept_a[1]))
            self.assertNotEqual(kept_a[0], '')
            self.assertIsNone(kept_a[2])
            self.assertEqual(live.replay(old_a), old_a)
            status, body = live.call('replay', delivery_id=old_public['delivery_id'])
            self.assertEqual((status, body.get('withdrawal_id')), (410, withdrawn['withdrawal_id']))

    def test_unused_track_and_zero_samples(self):
        with LiveFixture() as live:
            live.configure(frame_samples=2)
            live.stock(1, [(80, 70, 0), (120, 70, 0)])
            self.stop_source(live)
            monitor_b = self.issue(live, 1, 'b')
            self.assertEqual(monitor_b['samples'], [127, 127])
            self.assertEqual(monitor_b['used_microphone_ids'], ['mic-a'])
            self.apply(live, 'mic-b')
            self.assertEqual(live.replay(monitor_b), monitor_b)
            self.assertEqual(live.audio(1)['used_microphone_ids'], ['mic-a'])

    def test_rebind_after_withdrawal(self):
        with LiveFixture() as live:
            live.configure(frame_samples=2)
            live.stock(1, SHIFT_1)
            live.stock(2, SHIFT_1)
            self.stop_source(live)
            self.apply(live, 'mic-a')
            live.bind('b')
            self.assertEqual(live.audio(1, headset_id='H')['samples'], [80, 120])
            live.bind('a')
            self.assertEqual(live.audio(1, headset_id='H')['samples'], [110, 127])
            self.assertEqual(live.audio(2, headset_id='H')['samples'], [110, 127])

    def test_two_withdrawals_sum_then_clip(self):
        with LiveFixture() as live:
            live.configure(frame_samples=2)
            live.stock(1, [(60, 70, 70), (120, -70, 30)])
            self.stop_source(live)
            self.apply(live, 'mic-a')
            self.apply(live, 'mic-b')
            public = live.audio(1)
            self.assertEqual(public['samples'], [60, 120])
            self.assertEqual(public['used_microphone_ids'], [])
            with live.runtime.connection() as db:
                sealed = json.loads(db.execute(
                    "SELECT packet FROM receipts WHERE frame_no = '1'"
                ).fetchone()[0])
            self.assertEqual(sealed['microphones'], [])
            self.assertEqual(sealed['public_pcm'], [60, 120])


if __name__ == '__main__':
    unittest.main()
