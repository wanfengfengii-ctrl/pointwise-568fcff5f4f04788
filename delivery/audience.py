from delivery.ledger import AudioChannel, AudioContent
from receipt.catalog import AcceptedFrame


def render_audience(accepted: AcceptedFrame) -> AudioContent:
    frame = accepted.frame
    used = tuple(item.microphone_id for item in frame.microphones)
    return AudioContent(
        frame.public_pcm,
        frame.provenance,
        accepted.receipt_order,
        AudioChannel('public'),
        used,
    )
