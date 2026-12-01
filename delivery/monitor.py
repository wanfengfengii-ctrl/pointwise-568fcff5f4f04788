from delivery.ledger import AudioChannel, AudioContent
from headset.assignment import HeadsetAssignment
from production.pcm import clip_sample
from receipt.catalog import AcceptedFrame


def render_monitor(accepted: AcceptedFrame, assignment: HeadsetAssignment) -> AudioContent:
    frame = accepted.frame
    own = next(
        (item for item in frame.microphones
         if item.microphone_id == assignment.microphone_id),
        None,
    )
    totals = frame.linear_sum
    if own is not None:
        totals = tuple(total - sample
                       for total, sample in zip(totals, own.samples, strict=True))
    samples = tuple(clip_sample(total) for total in totals)
    used = tuple(item.microphone_id for item in frame.microphones
                 if item.microphone_id != assignment.microphone_id)
    channel = AudioChannel('monitor', assignment.reader_id,
                           assignment.microphone_id, assignment.headset_id)
    return AudioContent(samples, frame.provenance, accepted.receipt_order, channel, used)
