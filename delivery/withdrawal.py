"""Voice withdrawal bookkeeping.

A withdrawal removes one microphone from one accepted frame.  The receipt
keeps only the remaining tracks, so neither the withdrawn samples nor a mix
intermediate that could restore them stays online.  Repeating the same
withdrawal returns the original withdrawal id and receipt order.
"""
import sqlite3
from dataclasses import dataclass

from delivery.ledger import DeliveryLedger
from delivery.take import FrameNotReceived
from production.pcm import clip_sample
from production.seal import MicrophoneContribution, SealedFrame
from receipt.catalog import ReceiptCatalog
from receipt.envelope import decode_envelope, encode_envelope
from show.store import ProgramStore


class UnknownMicrophone(LookupError):
    pass


@dataclass(frozen=True, slots=True)
class Withdrawal:
    withdrawal_id: int
    receipt_order: int

    def to_dict(self) -> dict:
        return {'withdrawal_id': self.withdrawal_id, 'receipt_order': self.receipt_order}


class WithdrawalStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def initialize(self) -> None:
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS withdrawals (
                withdrawal_id INTEGER PRIMARY KEY AUTOINCREMENT,
                program_id TEXT NOT NULL,
                frame_no TEXT NOT NULL,
                microphone_id TEXT NOT NULL,
                receipt_order INTEGER NOT NULL,
                UNIQUE (program_id, frame_no, microphone_id)
            )
        ''')

    def find(self, program_id: str, frame_no: int, microphone_id: str) -> Withdrawal | None:
        row = self.db.execute('''
            SELECT withdrawal_id, receipt_order FROM withdrawals
            WHERE program_id = ? AND frame_no = ? AND microphone_id = ?
        ''', (program_id, str(frame_no), microphone_id)).fetchone()
        if row is None:
            return None
        return Withdrawal(*row)

    def first_id(self, program_id: str, frame_no: int,
                 microphone_ids: tuple[str, ...]) -> int | None:
        if not microphone_ids:
            return None
        marks = ','.join('?' for _ in microphone_ids)
        row = self.db.execute(f'''
            SELECT MIN(withdrawal_id) FROM withdrawals
            WHERE program_id = ? AND frame_no = ? AND microphone_id IN ({marks})
        ''', (program_id, str(frame_no), *microphone_ids)).fetchone()
        return row[0]

    def withdrawn_ids(self, program_id: str, frame_no: int) -> tuple[str, ...]:
        rows = self.db.execute('''
            SELECT microphone_id FROM withdrawals
            WHERE program_id = ? AND frame_no = ?
            ORDER BY withdrawal_id
        ''', (program_id, str(frame_no))).fetchall()
        return tuple(row[0] for row in rows)

    def _insert(self, program_id: str, frame_no: int,
                microphone_id: str, receipt_order: int) -> int:
        cursor = self.db.execute('''
            INSERT INTO withdrawals (program_id, frame_no, microphone_id, receipt_order)
            VALUES (?, ?, ?, ?)
        ''', (program_id, str(frame_no), microphone_id, receipt_order))
        return cursor.lastrowid


def _prune(frame: SealedFrame, microphone_id: str) -> SealedFrame:
    removed = [item for item in frame.microphones if item.microphone_id == microphone_id]
    remaining = tuple(
        item for item in frame.microphones if item.microphone_id != microphone_id
    )
    if not removed:
        return SealedFrame(frame.provenance, frame.public_pcm,
                           frame.linear_sum, remaining)
    withheld = removed[0].samples
    totals = tuple(total - sample for total, sample in zip(frame.linear_sum, withheld))
    return SealedFrame(
        frame.provenance,
        tuple(clip_sample(total) for total in totals),
        totals,
        tuple(MicrophoneContribution(item.microphone_id, item.samples)
              for item in remaining),
    )


def withdraw_voice(
    programs: ProgramStore,
    catalog: ReceiptCatalog,
    ledger: DeliveryLedger,
    program_id: str,
    frame_no: int,
    microphone_id: str,
) -> Withdrawal:
    program = programs.require(program_id)
    roster = (program.roster.a.microphone_id, program.roster.b.microphone_id)
    if microphone_id not in roster:
        raise UnknownMicrophone('microphone is not in the program roster')

    store = WithdrawalStore(catalog.db)
    with catalog.db:
        catalog.db.execute('BEGIN IMMEDIATE')
        existing = store.find(program_id, frame_no, microphone_id)
        if existing is not None:
            return existing
        row = catalog.row(program_id, frame_no)
        if row is None:
            raise FrameNotReceived('the specified program frame has not been accepted')
        receipt_order, packet = row
        frame = decode_envelope(packet).frame
        catalog.rewrite(program_id, frame_no, encode_envelope(_prune(frame, microphone_id)))
        withdrawal_id = store._insert(program_id, frame_no, microphone_id, receipt_order)
        ledger.purge_microphone(program_id, frame_no, microphone_id, withdrawal_id)
        return Withdrawal(withdrawal_id, receipt_order)
