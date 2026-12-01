import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from tests.support import LiveFixture, submission


POSITIONS = [(80, 70, 30), (120, 70, 30)]
KEY = {'program_id': 'river', 'frame_no': 1}
ROLES = ('public', 'a', 'b')


def stop_source(live):
    live.runtime.close_source()
    status, body = live.call('seal', **submission(99, POSITIONS))
    assert (status, body.get('error')) == (503, 'SOURCE_OFFLINE'), (status, body)


def issue(live, order, expected_samples, expected_mics=None):
    deliveries = {}
    for role in ('a', 'b', 'public'):
        if role != 'public':
            live.bind(role)
        delivery = live.audio(1, headset_id=None if role == 'public' else 'H')
        assert delivery['provenance']['frame_no'] == 1, delivery
        assert delivery['receipt_order'] == order, delivery
        assert delivery['samples'] == expected_samples[role], delivery
        if expected_mics is not None:
            actual = delivery['used_microphone_ids']
            assert sorted(actual) == sorted(expected_mics[role]), delivery
        deliveries[role] = delivery
    assert len({delivery['delivery_id'] for delivery in deliveries.values()}) == 3
    return deliveries


def capture(path):
    with LiveFixture(path) as live:
        live.configure(frame_samples=2)
        packet = live.seal(1, POSITIONS)
        receipt = live.accept(packet)
        control_packet = live.seal(2, POSITIONS)
        control_receipt = live.accept(control_packet)
        assert (receipt['receipt_order'], control_receipt['receipt_order']) == (1, 2)
        stop_source(live)
        old = issue(live, receipt['receipt_order'], {
            'public': [127, 127], 'a': [110, 127], 'b': [127, 127],
        })
        control = live.audio(2)
        assert control['samples'] == [127, 127], control
        assert live.replay(old['a']) == old['a']
        assert live.accept(packet) == receipt
        return {'packet': packet, 'receipt': receipt, 'old': old,
                'control_packet': control_packet, 'control_receipt': control_receipt,
                'control': control}


def withdraw(live, receipt, microphone):
    reply = live.ok('withdraw-voice', **KEY, microphone_id=microphone)
    identifier = reply['withdrawal_id']
    assert ((type(identifier) is int and identifier > 0)
            or (isinstance(identifier, str) and identifier)), reply
    assert reply['receipt_order'] == receipt['receipt_order'], reply
    return reply


def check_replay(live, delivery, *withdrawal_ids):
    status, body = live.call('replay', delivery_id=delivery['delivery_id'])
    if withdrawal_ids:
        assert status == 410, (status, body, delivery['delivery_id'])
        assert body.get('withdrawal_id') in withdrawal_ids and 'samples' not in body, body
    else:
        assert status == 200 and body == delivery, (status, body, delivery)


def redeliver(live, state):
    status, body = live.call('accept', **state['packet'])
    assert status in (200, 409), (status, body)
    if status == 200:
        assert all(body[key] == value for key, value in state['receipt'].items()), body
    assert live.accept(state['control_packet']) == state['control_receipt']
    assert live.replay(state['control']) == state['control']


def inspect_database(path, label):
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        print(label)
        for line in db.iterdump():
            print(line)


def verify(path, state, inspect):
    receipt = state['receipt']
    order = receipt['receipt_order']
    old = state['old']
    with LiveFixture(path) as live:
        stop_source(live)
        request = {**KEY, 'microphone_id': 'mic-a'}
        for bad in ({'frame_no': 55}, {'microphone_id': 'foreign'}, {'program_id': 'foreign'}):
            status, body = live.call('withdraw-voice', **{**request, **bad})
            assert status == 404, (status, body)
        for role in ROLES:
            check_replay(live, old[role])
        first = withdraw(live, receipt, 'mic-a')
        first_id = first['withdrawal_id']
        redeliver(live, state)
        check_replay(live, old['a'])
        check_replay(live, old['public'], first_id)
        check_replay(live, old['b'], first_id)
        mid = issue(live, order, {'public': [110, 127], 'a': [110, 127], 'b': [80, 120]},
                    {'public': ['mic-b'], 'a': ['mic-b'], 'b': []})
    if inspect:
        inspect_database(path, 'AFTER_MIC_A')

    with LiveFixture(path) as live:
        stop_source(live)
        assert withdraw(live, receipt, 'mic-a') == first
        check_replay(live, old['a'])
        second = withdraw(live, receipt, 'mic-b')
        second_id = second['withdrawal_id']
        assert second_id != first_id
        redeliver(live, state)
        last = issue(live, order, {role: [80, 120] for role in ROLES}, {role: [] for role in ROLES})
    if inspect:
        inspect_database(path, 'AFTER_MIC_B')

    with LiveFixture(path) as live:
        assert withdraw(live, receipt, 'mic-a') == first
        assert withdraw(live, receipt, 'mic-b') == second
        check_replay(live, old['a'], second_id)
        check_replay(live, old['b'], first_id)
        check_replay(live, old['public'], first_id, second_id)
        check_replay(live, mid['a'], second_id)
        check_replay(live, mid['public'], second_id)
        check_replay(live, mid['b'])
        for role in ROLES:
            check_replay(live, last[role])
    print(json.dumps({'withdrawals': [first, second], 'after_first': mid, 'after_second': last},
                     ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description='Run the read-aloud microphone withdrawal example')
    parser.add_argument('mode', choices=('baseline', 'capture', 'verify'))
    parser.add_argument('path', nargs='?', type=Path)
    parser.add_argument('--inspect', action='store_true')
    args = parser.parse_args()
    if args.mode == 'baseline' or (args.mode == 'verify' and args.path is None):
        with TemporaryDirectory(prefix='voice-withdrawal-') as directory:
            path = Path(directory) / 'live.sqlite3'
            state = capture(path)
            if args.mode == 'baseline':
                print(json.dumps({role: state['old'][role]['samples'] for role in ROLES}))
            else:
                verify(path, state, args.inspect)
        return
    if args.path is None:
        parser.error('capture requires a new database path')
    fixture = args.path.with_name(args.path.name + '.fixture.json')
    if args.mode == 'capture':
        if args.path.exists() or fixture.exists():
            parser.error('the database or its fixture already exists')
        state = capture(args.path)
        with fixture.open('x', encoding='utf-8') as output:
            json.dump(state, output, ensure_ascii=False)
        print(json.dumps({role: state['old'][role]['samples'] for role in ROLES}))
    else:
        if not args.path.is_file() or not fixture.is_file():
            parser.error('the database and its captured client fixture are required')
        verify(args.path, json.loads(fixture.read_text(encoding='utf-8')), args.inspect)


if __name__ == '__main__':
    main()
