import json
import sqlite3
from dataclasses import asdict, dataclass, field

from production.seal import FrameProvenance


@dataclass(frozen=True, slots=True)
class AudioChannel:
    kind: str
    reader_id: str | None = None
    microphone_id: str | None = None
    headset_id: str | None = None

    def to_dict(self) -> dict:
        if self.kind == 'public':
            return {'kind': self.kind}
        return asdict(self)


@dataclass(frozen=True, slots=True)
class AudioContent:
    samples: tuple[int, ...]
    provenance: FrameProvenance
    receipt_order: int
    channel: AudioChannel
    used_microphone_ids: tuple[str, ...] = field(default=())

    def to_dict(self) -> dict:
        return {
            'samples': list(self.samples),
            'provenance': self.provenance.to_dict(),
            'receipt_order': self.receipt_order,
            'channel': self.channel.to_dict(),
            'used_microphone_ids': list(self.used_microphone_ids),
        }

    @classmethod
    def from_dict(cls, data: dict) -> 'AudioContent':
        return cls(
            tuple(data['samples']),
            FrameProvenance.from_dict(data['provenance']),
            data['receipt_order'],
            AudioChannel(**data['channel']),
            tuple(data.get('used_microphone_ids', ())),
        )


@dataclass(frozen=True, slots=True)
class AudioDelivery:
    delivery_id: int
    content: AudioContent

    def to_dict(self) -> dict:
        return {'delivery_id': self.delivery_id, **self.content.to_dict()}


class DeliveryLedger:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def initialize(self) -> None:
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS deliveries (
                delivery_id INTEGER PRIMARY KEY,
                snapshot TEXT NOT NULL,
                program_id TEXT NOT NULL DEFAULT '',
                frame_no TEXT NOT NULL DEFAULT '',
                used_microphone_ids TEXT NOT NULL DEFAULT '[]',
                withdrawn_withdrawal_id INTEGER
            )
        ''')
        columns = {row[1] for row in self.db.execute('PRAGMA table_info(deliveries)')}
        added = {
            'program_id': "TEXT NOT NULL DEFAULT ''",
            'frame_no': "TEXT NOT NULL DEFAULT ''",
            'used_microphone_ids': "TEXT NOT NULL DEFAULT '[]'",
            'withdrawn_withdrawal_id': 'INTEGER',
        }
        for name, definition in added.items():
            if name not in columns:
                self.db.execute(
                    f'ALTER TABLE deliveries ADD COLUMN {name} {definition}'
                )

    def record(self, content: AudioContent) -> AudioDelivery:
        provenance = content.provenance
        snapshot = json.dumps(content.to_dict(), separators=(',', ':'))
        microphone_ids = json.dumps(list(content.used_microphone_ids), separators=(',', ':'))
        with self.db:
            cursor = self.db.execute('''
                INSERT INTO deliveries
                    (snapshot, program_id, frame_no, used_microphone_ids)
                VALUES (?, ?, ?, ?)
            ''', (snapshot, provenance.program_id, str(provenance.frame_no), microphone_ids))
            delivery_id = cursor.lastrowid
        return AudioDelivery(delivery_id, content)

    def find(self, delivery_id: int) -> AudioDelivery | None:
        if not 0 < delivery_id < 2**63:
            return None
        row = self.db.execute(
            'SELECT snapshot FROM deliveries WHERE delivery_id = ?', (delivery_id,)
        ).fetchone()
        if row is None or not row[0]:
            return None
        return AudioDelivery(delivery_id, AudioContent.from_dict(json.loads(row[0])))

    def withdrawal_for(self, delivery_id: int) -> int | None:
        if not 0 < delivery_id < 2**63:
            return None
        row = self.db.execute(
            'SELECT withdrawn_withdrawal_id FROM deliveries WHERE delivery_id = ?',
            (delivery_id,),
        ).fetchone()
        return None if row is None else row[0]

    def _used_ids(self, delivery_id: int, snapshot: str, stored: str) -> tuple[str, ...]:
        ids = tuple(json.loads(stored))
        if ids or not snapshot:
            return ids
        content = AudioContent.from_dict(json.loads(snapshot))
        return content.used_microphone_ids

    def purge_microphone(
        self, program_id: str, frame_no: int, microphone_id: str, withdrawal_id: int
    ) -> None:
        """Clear online PCM of deliveries that used the withdrawn track.

        Rows that used the track are marked with the withdrawal that removed
        it and their stored delivery object is dropped.  Rows that never used
        the track stay byte-for-byte replayable.
        """
        rows = self.db.execute('''
            SELECT delivery_id, snapshot, used_microphone_ids FROM deliveries
            WHERE program_id = ? AND frame_no = ? AND withdrawn_withdrawal_id IS NULL
        ''', (program_id, str(frame_no))).fetchall()
        for delivery_id, snapshot, stored in rows:
            if microphone_id not in self._used_ids(delivery_id, snapshot, stored):
                continue
            self.db.execute('''
                UPDATE deliveries
                SET snapshot = '', used_microphone_ids = '[]', withdrawn_withdrawal_id = ?
                WHERE delivery_id = ?
            ''', (withdrawal_id, delivery_id))
